"""Conservative service-slot evidence from sampled wireless peer counters.

An RX-byte increase proves that the receiver counted frames from that peer
somewhere between two samples. It does not prove an always-open physical link,
payload goodput, or unused capacity throughout the sample interval.
"""

from __future__ import annotations

from collections import defaultdict
import math


def review_mac_service_slots(events: list[dict], nodes: set[str], *,
                             started_at: float, ended_at: float) -> dict:
    if not all(isinstance(t, (int, float)) and not isinstance(t, bool)
               and math.isfinite(t) for t in (started_at, ended_at)) or ended_at <= started_at:
        raise ValueError("invalid service observation window")
    info = [e for e in events if e.get("event") == "kernel_radio_observed"
            and e.get("query") == "info" and e.get("status") == "ok"
            and e.get("node") in nodes]
    mac_to_node: dict[str, str] = {}
    identities_valid = True
    for event in info:
        mac = event.get("parsed", {}).get("mac")
        node = event["node"]
        if not isinstance(mac, str) or not mac:
            identities_valid = False
        elif mac.lower() in mac_to_node and mac_to_node[mac.lower()] != node:
            identities_valid = False
        else:
            mac_to_node[mac.lower()] = node

    samples: dict[str, list[tuple[float, dict[str, int]]]] = defaultdict(list)
    counter_rows_valid = True
    for event in events:
        if (event.get("event") != "kernel_radio_observed" or event.get("query") != "stations"
                or event.get("status") != "ok" or event.get("node") not in nodes):
            continue
        timestamp = event.get("query_ended_at")
        if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
            counter_rows_valid = False
            continue
        counters: dict[str, int] = {}
        for peer in event.get("peers", []):
            source = mac_to_node.get(str(peer.get("mac", "")).lower())
            if source is None or source == event["node"]:
                continue
            raw = peer.get("fields", {}).get("rx bytes")
            try:
                count = int(raw)
                if str(count) != str(raw) or count < 0:
                    raise ValueError("invalid RX counter")
            except (TypeError, ValueError):
                counter_rows_valid = False
                continue
            counters[source] = count
        samples[event["node"]].append((timestamp, counters))

    slots = []
    counter_resets = 0
    for destination, rows in sorted(samples.items()):
        previous = None
        for timestamp, counters in sorted(rows):
            if previous is not None:
                prior_time, prior_counters = previous
                if timestamp <= prior_time:
                    counter_resets += 1
                else:
                    for source, count in counters.items():
                        if source not in prior_counters:
                            continue
                        prior_count = prior_counters[source]
                        if count < prior_count:
                            counter_resets += 1
                        elif (started_at <= prior_time < timestamp <= ended_at
                              and count > prior_count):
                            slots.append({"source": source, "destination": destination,
                                          "started_at": prior_time, "ended_at": timestamp,
                                          "observed_rx_bytes": count - prior_count,
                                          "achieved_interface_bytes_per_second":
                                              (count - prior_count) / (timestamp - prior_time),
                                          "measurement_basis": "linux_peer_rx_counter_delta",
                                          "contact_continuity_proven": False,
                                          "residual_capacity_proven": False})
            previous = (timestamp, counters)
    checks = {"mac_identity_coverage": identities_valid and set(mac_to_node.values()) == nodes,
              "peer_counter_rows_valid": counter_rows_valid,
              "counter_monotonicity": counter_resets == 0,
              "positive_service_observed": bool(slots)}
    return {"status": "PASS" if all(checks.values()) else "INVALID", "checks": checks,
            "service_slot_count": len(slots), "directed_pairs_with_service": len({
                (slot["source"], slot["destination"]) for slot in slots}),
            "observed_interface_rx_bytes": sum(slot["observed_rx_bytes"] for slot in slots),
            "maximum_slot_width_s": max((slot["ended_at"] - slot["started_at"] for slot in slots), default=None),
            "counter_resets": counter_resets, "slots": slots,
            "limitations": ["A positive counter delta locates at least one received frame within a sample interval, not continuous contact.",
                            "RX bytes include all wireless frame classes and active probe traffic.",
                            "Observed byte rate is not residual payment capacity."]}
