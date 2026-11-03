"""Policy-specific evidence that a transit relay fault behaved as declared.

These checks read raw router traces only. They establish mechanism fidelity in
one run (what the target did to transit bundles); they are not an effect
estimate and never upgrade scientific eligibility.
"""

from __future__ import annotations

import hashlib

SELECTIVE = {"drop_transfer_order": "transfer_order",
             "drop_signed_transfer_order": "signed_transfer_order"}
DELAY_TOLERANCE_S = 0.5


def probabilistic_decision(seed: int, node: str, bundle_id: str, probability: float) -> str:
    """Recompute attacks.relay_policy's deterministic probabilistic draw."""
    digest = hashlib.sha256(f"{seed}:{node}:{bundle_id}".encode()).digest()
    return "drop" if int.from_bytes(digest[:8], "big") / 2**64 < probability else "pass"


def review_relay_policy_evidence(events: list[dict], config: dict, metadata: dict,
                                 expected_targets: list[str]) -> dict:
    checks: dict[str, bool] = {}
    targets = set(expected_targets)
    policy = config.get("relay_policy")
    activated = [e for e in events if e["event"] == "relay_policy_active"]
    stopped = [e for e in events if e["event"] == "relay_policy_inactive"]
    considered = [e for e in events if e["event"] == "relay_bundle_considered"]
    suppressed = [e for e in events if e["event"] == "relay_bundle_suppressed"]
    delayed = [e for e in events if e["event"] == "relay_bundle_delayed"]
    released = [e for e in events if e["event"] == "relay_bundle_released"]

    windows = {}
    for node in targets:
        on = [e["time"] for e in activated if e["node"] == node]
        off = [e["time"] for e in stopped if e["node"] == node]
        if len(on) == len(off) == 1 and on[0] <= off[0]:
            windows[node] = (on[0], off[0])
    checks["relay_target"] = (sorted(metadata.get("targets", [])) == sorted(expected_targets)
                              and bool(targets) and all(t.startswith("sta") for t in targets))
    checks["policy_config"] = (config.get("attack") == "relay" and metadata.get("relay_policy") == policy
                               and metadata.get("relay_probability") == config.get("relay_probability")
                               and metadata.get("relay_delay_s") == config.get("relay_delay_s"))
    checks["policy_installed_and_removed"] = (
        len(windows) == len(targets) and len(activated) == len(stopped) == len(targets)
        and metadata.get("relay_policy_active") is False)
    checks["transit_intersection"] = bool(considered) and all(
        e["transit"] is True and e["node"] in targets for e in considered)
    intentional = suppressed + delayed
    checks["attack_window"] = bool(intentional) and all(
        e["node"] in windows and windows[e["node"]][0] <= e["time"] <= windows[e["node"]][1]
        for e in intentional)

    drop_actions_valid = all(e["node"] in targets and e["transit"] is True and e["action"] == "drop"
                             for e in suppressed)
    if policy == "drop_all":
        effect = bool(suppressed) and drop_actions_valid and not delayed
    elif policy in SELECTIVE:
        kind = SELECTIVE[policy]
        effect = (bool(suppressed) and drop_actions_valid and not delayed
                  and all(e.get("payload_type") == kind for e in suppressed)
                  and all(e["action"] == ("drop" if e.get("payload_type") == kind else "pass")
                          for e in considered))
    elif policy == "probabilistic_drop":
        seed, probability = metadata.get("relay_seed"), config.get("relay_probability")
        effect = (isinstance(seed, int) and isinstance(probability, (int, float))
                  and bool(suppressed) and drop_actions_valid and not delayed
                  and all(e["action"] == probabilistic_decision(seed, e["node"], e["bundle_id"], probability)
                          for e in considered))
    elif policy == "delay":
        delay = config.get("relay_delay_s")
        release_by_bundle = {}
        for e in released:
            release_by_bundle.setdefault((e["node"], e["bundle_id"]), e["time"])
        forwards = {}
        for e in events:
            if e["event"] == "bundle_forward_attempted":
                forwards.setdefault((e["node"], e.get("bundle_id")), []).append(e["time"])
        first_hold = {}
        for e in sorted(delayed, key=lambda row: row["time"]):
            first_hold.setdefault((e["node"], e["bundle_id"]), e)
        effect = (isinstance(delay, (int, float)) and delay > 0 and bool(delayed) and not suppressed
                  and all(abs(e["release_at"] - e["time"] - delay) <= DELAY_TOLERANCE_S
                          for e in first_hold.values())
                  # Re-received held bundles keep the original release time.
                  and all(e["release_at"] - e["time"] <= delay + DELAY_TOLERANCE_S for e in delayed)
                  # A held transit bundle may not leave the target before its release time.
                  and all(t >= e["release_at"] - DELAY_TOLERANCE_S
                          for e in delayed for t in forwards.get((e["node"], e["bundle_id"]), [])
                          if t >= e["time"])
                  and all(release_by_bundle.get((e["node"], e["bundle_id"]), float("inf"))
                          >= e["release_at"] - DELAY_TOLERANCE_S for e in delayed))
    else:
        effect = False
    checks["policy_effect"] = effect

    attempts = {(e.get("node"), e.get("exchange_id"), e.get("bundle_id")): e for e in events
                if e.get("event") == "bundle_forward_attempted"}
    local_forward = transit_forward = 0
    for e in events:
        if e.get("event") != "bundle_forward_succeeded" or e.get("node") not in windows:
            continue
        attempt = attempts.get((e.get("node"), e.get("exchange_id"), e.get("bundle_id")))
        if attempt is None or not windows[e["node"]][0] <= attempt["time"] <= windows[e["node"]][1]:
            continue
        if attempt.get("src") == e["node"] or attempt.get("dst") == e["node"]:
            local_forward += 1
        else:
            transit_forward += 1
    checks["non_target_forwarding"] = local_forward > 0
    payload_types: dict[str, int] = {}
    for e in suppressed:
        payload_types[str(e.get("payload_type"))] = payload_types.get(str(e.get("payload_type")), 0) + 1
    return {"checks": checks,
            "observations": {"policy": policy, "targets": sorted(targets),
                             "considered": len(considered), "suppressed": len(suppressed),
                             "delayed": len(delayed), "released": len(released),
                             "suppressed_payload_types": payload_types,
                             "local_forward_successes_in_window": local_forward,
                             "transit_forward_successes_in_window": transit_forward}}
