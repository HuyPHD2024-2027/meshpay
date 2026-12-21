"""Read raw ICDCS logs without changing measurements or discarding failures."""
import gzip
import json
from pathlib import Path

from .icdcs2027 import VALIDATORS


def records(path):
    reader = gzip.open if path.suffix == ".gz" else open
    with reader(path, "rt") as stream:
        for line in stream:
            yield json.loads(line)


def cohort(t):
    if t + 60 <= 120:
        return "before"
    if 120 <= t and t + 60 <= 240:
        return "during"
    return "after" if t >= 240 else "crossing"


def recovery(bins, control):
    """First qualifying triple in [240,420). None denotes right censoring."""
    if min(len(bins), len(control)) < 42:
        raise ValueError("incomplete injection bins")
    for start in range(24, 40):
        if all(control[j] > 0 and bins[j] >= .9 * control[j] for j in range(start, start + 3)):
            return start * 10 - 240
    return None


def first_votes(events, epoch):
    votes = {}
    for e in events:
        if (e["event"] == "signed_transfer_order_delivered_to_collector"
                and e["epoch"] == epoch and e["authority"] in VALIDATORS
                and e["signature_valid"] and e["matches_created_order"]
                and e["accepted_by_collector"] is True):
            v = votes.setdefault(e["order_id"], {})
            a = e["authority"]
            v[a] = min(v.get(a, e["time"]), e["time"])
    return votes


def audit(folder, spec):
    folder = Path(folder)
    report = json.loads((folder / "benchmark.json").read_text())
    safety = json.loads((folder / "byzantine_safety.json").read_text())
    actors = json.loads((folder / "byzantine_metadata.json").read_text())["authorities"]
    timing = report["timing"]
    t0 = timing["started_at"]
    duration = spec["duration"]
    window = duration + spec["drain"]
    end = min(timing["ended_at"], t0 + window)
    issues = set()
    if report.get("run_valid") is False:
        issues.add("benchmark_invalid")
    if timing["traffic_ended_at"] < t0 + duration or end < t0 + window:
        issues.add("short_window")
    weights = actors["weights"]
    if set(weights) != set(VALIDATORS) or len(set(weights.values())) != 1 or min(weights.values()) <= 0:
        issues.add("unexpected_committee")
    if set(actors["byzantine"]) != set(spec["validators"]):
        issues.add("wrong_validators")
    votes = first_votes(records(folder / "traces/payments.jsonl"), actors["epoch"])
    created, certified, accepted = {}, {}, set()
    transitions = {node: [] for node in spec["relays"]}
    observed = {a: [] for a in spec["validators"]}
    withheld = dict.fromkeys(spec["validators"], 0)
    signed = 0
    for e in records(folder / "payment.log"):
        event, oid, t = e["event"], e.get("order_id"), e["time"]
        if event in {"attack_failed", "attack_cleanup_failed", "delivery_handler_error"}:
            issues.add(event)
        if event == "relay_policy_applied":
            if e["node"] not in transitions or e["policy"] != "drop_all":
                issues.add("unexpected_relay")
            else:
                transitions[e["node"]].append((e["active"], t - t0))
        if event == "authority_phase_observed" and e["actor"] in observed:
            observed[e["actor"]].append((e["phase"], t - t0))
        if (event == "byzantine_action_accepted" and e.get("actor") in withheld
                and e.get("reason") in {"authority_remained_silent", "selective_withhold_applied"}
                and t0 <= t <= end):
            withheld[e["actor"]] += 1
            if spec["timed"] and e.get("phase") != "during_attack":
                issues.add("withholding_outside_fault")
        if not t0 <= t <= end:
            continue
        if event == "payment_created":
            if oid in created or t >= t0 + duration:
                issues.add("duplicate_or_late_creation")
            created[oid] = (t, e["sender_host"])
        elif event == "confirmation_created":
            signers = set(e["signers"])
            if len(signers) < 6 or len(signers) != len(e["signers"]) or not signers <= set(VALIDATORS):
                issues.add("invalid_certificate_signers")
            certified[oid] = min(certified.get(oid, t), t)
        elif event == "payment_accepted":
            accepted.add(oid)
        elif event == "authority_signed_transfer":
            signed += 1
    if len(created) != spec["expected"]:
        issues.add("offered_load_mismatch")
    if certified.keys() - created.keys():
        issues.add("unknown_confirmation")
    suppressed = {}
    for node, changes in transitions.items():
        if [active for active, _ in changes] != [True, False]:
            issues.add("missing_relay_transition")
        elif spec["timed"] and not (120 <= changes[0][1] < 240 <= changes[1][1] < duration):
            issues.add("unexpected_relay_window")
        elif not spec["timed"] and (changes[0][1] > 0 or changes[1][1] < window):
            issues.add("short_relay_window")
        path = folder / "traces" / f"router-{node}.jsonl.gz"
        suppressed[node] = sum(e["event"] == "relay_bundle_suppressed" and t0 <= e["time"] <= end
                               for e in records(path))
    bins = [0] * (window // 10)
    rows = []
    for oid, (t, host) in created.items():
        dt = t - t0
        done = certified.get(oid)
        if done is not None:
            bins[min(len(bins) - 1, int((done - t0) // 10))] += 1
            if done < t or sum(t <= x <= done for x in votes.get(oid, {}).values()) < 6:
                issues.add("unverified_completion")
        replies = {a: x - t for a, x in votes.get(oid, {}).items() if t <= x <= end}
        row = dict(order_id=oid, host=host, created_s=dt, replies_s=replies,
                   cohort=cohort(dt) if spec["timed"] else "persistent",
                   latency_s=done - t if done is not None else None, observed_s=end - t,
                   accepted=oid in accepted, deadlines={})
        for d in (15, 30, 45, 60):
            if t + d > end:
                row["deadlines"][d] = None
                issues.add("censored_deadline")
            else:
                row["deadlines"][d] = dict(success=done is not None and done <= t + d,
                                            shortfall=max(0, 6 - sum(x <= d for x in replies.values())))
        rows.append(row)
    eligible = (not issues and not transitions and not observed and signed > 0
                and bool(certified) and safety.get("safety_violation_observed") is False
                and safety.get("total_weight_units") == sum(weights.values()))
    return dict(issues=sorted(issues), eligible_honest_control=eligible, safety=safety,
                withheld=withheld, relay_changes=transitions, phases_observed=observed, suppressed=suppressed,
                zero_exposure=[n for n, count in suppressed.items() if not count],
                certifications_per_10s=bins, certified_tps=sum(bins) / window if not issues else None,
                requests=rows)
