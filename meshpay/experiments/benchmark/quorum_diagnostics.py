"""Observational diagnostics, not a proof of temporal reachability or safety."""
from collections import Counter, defaultdict


def quorum_diagnostics(events, created, confirmed, accepted, snapshots):
    rows = {}
    groups = defaultdict(Counter)
    reasons = Counter()
    coverage = Counter(e.get("event") for e in events)
    # Older logs lack identities/decisions; do not silently interpret these as zero.
    available = any(e.get("epoch") is not None for e in created.values())
    snapshots = {str(k): v for k, v in snapshots.items()}
    indexed = defaultdict(list)
    for e in events:
        if e.get("order_id") is not None:
            indexed[str(e["order_id"])].append(e)
    for oid, start in created.items():
        sender = str(start.get("sender_host") or str(start.get("sender", "")).split("/")[0])
        recipient = str(start.get("recipient_host") or str(start.get("recipient", "")).split("/")[0])
        epochs = defaultdict(lambda: {"reached": set(), "signed": {}, "delivered": set(),
                                     "validated": {}, "rejected": set()})
        rejection_reasons = Counter()
        certificate_delivered = False
        for e in indexed[str(oid)]:
            kind = e.get("event")
            epoch = e.get("epoch")
            authority = e.get("authority")
            if kind == "payment_payload_delivered" and e.get("payload_type") == "confirmation_order" and e.get("node") == recipient:
                certificate_delivered = True
            if epoch is None:
                continue
            row = epochs[str(epoch)]
            if kind == "payment_payload_delivered":
                if e.get("payload_type") == "transfer_order" and e.get("is_authority") is True:
                    row["reached"].add(str(e["node"]))
                elif e.get("payload_type") == "signed_transfer_order" and e.get("node") == sender and authority:
                    row["delivered"].add(str(authority))
            elif kind == "authority_signed_transfer" and authority:
                row["signed"][str(authority)] = e.get("weight_units")
            elif kind == "authority_transfer_decision" and authority and e.get("accepted") is False:
                row["rejected"].add(str(authority))
                rejection_reasons["authority:" + str(e.get("reason", "unknown"))] += 1
            elif kind == "collector_vote_decision" and authority and e.get("node") == sender:
                if e.get("accepted") is True:
                    row["validated"][str(authority)] = e.get("weight_units")
                elif e.get("accepted") is False:
                    rejection_reasons["collector:" + str(e.get("reason", "unknown"))] += 1
        if start.get("epoch") is not None:
            epochs[str(start["epoch"])]
        details = {}
        for epoch, data in epochs.items():
            snap = snapshots.get(epoch, {})
            weights = snap.get("weights", snap.get("weights_by_authority", {}))
            if not isinstance(weights, dict):
                weights = {}
            total = snap.get("total_weight_units")
            threshold = 2 * total // 3 + 1 if isinstance(total, int) and total > 0 else None
            def weight(ids):
                values = [weights.get(a) for a in ids]
                return sum(values) if all(isinstance(v, int) for v in values) and weights else None
            details[epoch] = {
                "authorities_reached": sorted(data["reached"]),
                "authorities_signed": sorted(data["signed"]),
                "authorities_rejected": sorted(data["rejected"]),
                "votes_delivered": sorted(data["delivered"]),
                "votes_validated": sorted(data["validated"]),
                "reached_weight_units": weight(data["reached"]),
                "signed_weight_units": weight(data["signed"]),
                "delivered_weight_units": weight(data["delivered"]),
                "collected_weight_units": weight(data["validated"]),
                "quorum_threshold_units": threshold,
            }
        def sufficient(field):
            return any(d[field] is not None and d["quorum_threshold_units"] is not None
                       and d[field] >= d["quorum_threshold_units"] for d in details.values())
        if oid in accepted:
            status = "accepted"
        elif oid in confirmed:
            status = "certificate_received_not_accepted" if certificate_delivered else "certificate_delivery_not_observed"
        elif not available or not details or not all(d["quorum_threshold_units"] is not None and d["signed_weight_units"] is not None for d in details.values()):
            status = "insufficient_instrumentation"
        elif sufficient("collected_weight_units"):
            status = "quorum_collected_no_confirmation"
        elif sufficient("delivered_weight_units"):
            status = "vote_validation_shortfall"
        elif sufficient("signed_weight_units"):
            status = "vote_delivery_shortfall"
        elif sufficient("reached_weight_units"):
            status = "authority_signing_shortfall"
        else:
            status = "order_delivery_shortfall"
        rows[str(oid)] = {"sender_host": sender, "recipient_host": recipient, "epochs": details,
                          "confirmed": oid in confirmed, "accepted": oid in accepted,
                          "certificate_delivery_observed": certificate_delivered,
                          "failure_reason": status, "rejection_reasons": dict(rejection_reasons)}
        groups[sender][status] += 1
        reasons[status] += 1
    return {"schema_version": 1, "summary": dict(reasons),
            "by_sender_host": {k: dict(v) for k, v in sorted(groups.items())},
            "orders": rows, "event_counts": dict(coverage),
            "note": "Observed pipeline stages only; missing events are not proof of network unreachability. "
                    "Weights are epoch-specific committee weights, never summed across epochs. "
                    "Collector decisions are non-atomic observational snapshots; signed and delivered weights "
                    "represent observed identities, not independently verified signatures."}
