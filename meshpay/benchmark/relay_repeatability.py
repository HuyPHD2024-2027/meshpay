"""Gate 3 repeatability of relay fault mechanisms across retained real smokes.

Classification per run (read-only; the current reviewers are re-applied):

* ``MECHANISM_PASS``      – topology realized and every relay-smoke check passed.
* ``EMULATION_NO_CONTACT`` – zero successful directed probes during traffic; the
  emulator produced no usable links, so the policy was never exercised.
* ``TOPOLOGY_NOT_REALIZED`` – links existed but the preset's measured-support
  check failed (e.g. a branch missing or a direct bypass), so the run does not
  test the intended topology.
* ``MECHANISM_FAIL``      – links and topology were present but a relay
  mechanism check failed. Blocks the gate.
* ``RUN_INVALID``         – integrity, process, matched-workload, or protocol
  trace failure with links present. Blocks the gate until diagnosed.

The emulation-failure rate is reported, never hidden, and never counted as a
policy pass. Repeats share the baseline seed: this measures mechanism
repeatability under emulation variability, not an attack effect.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from dtn.tracing import read_traces

POLICIES = ("drop_all", "drop_transfer_order", "drop_signed_transfer_order",
            "probabilistic_drop", "delay")
MECHANISM_CHECKS = {"relay_target", "policy_config", "policy_installed_and_removed",
                    "transit_intersection", "attack_window", "policy_effect",
                    "non_target_forwarding", "cleanup_record"}
BLOCKING = {"MECHANISM_FAIL", "RUN_INVALID"}


def _hashes_match(run_dir: Path) -> bool:
    try:
        hashes = json.loads((run_dir / "output_hashes.json").read_text())
    except (OSError, ValueError):
        return False
    return bool(hashes) and all(
        (run_dir / name).is_file() and hashlib.sha256((run_dir / name).read_bytes()).hexdigest() == digest
        for name, digest in hashes.items())


def classify_relay_smoke(run_dir: Path) -> dict:
    from meshpay.benchmark.relay_placement import topology_probe_check
    from meshpay.benchmark.trace_validation import review_trace
    from scripts.run_meshpay_relay_smoke import review_relay_smoke

    run_dir = Path(run_dir)
    row = {"run_dir": str(run_dir), "run_id": run_dir.name}
    try:
        config = json.loads((run_dir / "benchmark_config.json").read_text())
        manifest = json.loads((run_dir / "manifest.json").read_text())
        status = json.loads((run_dir / "run_status.json").read_text())
        timing = json.loads((run_dir / "benchmark.json").read_text())["timing"]
        row.update(policy=config.get("relay_policy"), topology=config.get("static_topology", "line"),
                   seed=config.get("seed"), probability=config.get("relay_probability"),
                   delay_s=config.get("relay_delay_s"), baseline=manifest.get("matched_baseline_id"))
        probes = read_traces([run_dir / "traces/directed_probes.jsonl"])
        start, end = timing["started_at"], timing["traffic_ended_at"]
        window = [e for e in probes if e.get("event") == "directed_probe_result"
                  and start <= e.get("time", -1) <= end]
        row["traffic_window_probe_successes"] = sum(e.get("success") is True for e in window)
        nodes = [f"sta{i}" for i in range(1, config["clients"] + 1)] + [
            f"auth{i}" for i in range(1, config["authorities"] + 1)]
        topo = topology_probe_check(row["topology"], probes, start, end, nodes)
        row["topology_supported"] = True if topo is None else topo[1]
        if row["traffic_window_probe_successes"] == 0:
            row["classification"] = "EMULATION_NO_CONTACT"
            return row
        if not row["topology_supported"]:
            row["classification"] = "TOPOLOGY_NOT_REALIZED"
            return row
        trace = review_trace(run_dir, allow_incomplete_progress=True)
        review = review_relay_smoke(run_dir, Path(manifest["matched_baseline_id"]), trace)
        row["checks"] = review["checks"]
        row["findings"] = review["findings"]
        row["observations"] = review.get("observations", {})
        mechanism_failed = [n for n in MECHANISM_CHECKS if review["checks"].get(n) is False]
        integrity_failed = (not _hashes_match(run_dir) or status.get("exit_code") != 0
                            or any(review["checks"].get(n) is False for n in
                                   ("process_trace", "matched_logical_workload", "authority_weight_control"))
                            or (review["validation_status"] != "PASS" and not mechanism_failed))
        row["classification"] = ("RUN_INVALID" if integrity_failed
                                 else "MECHANISM_FAIL" if mechanism_failed else "MECHANISM_PASS")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        row["classification"] = "RUN_INVALID"
        row["findings"] = [f"{type(exc).__name__}: {exc}"]
    return row


def review_repeatability(run_dirs: list[Path], *, minimum_passes: int = 3,
                         topology: str = "redundant_diamond") -> dict:
    rows = [classify_relay_smoke(Path(r)) for r in run_dirs]
    if len({r["run_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate run directories supplied")
    per_policy = {}
    for policy in POLICIES:
        selected = [r for r in rows if r.get("policy") == policy and r.get("topology") == topology]
        counts = {name: sum(r["classification"] == name for r in selected) for name in (
            "MECHANISM_PASS", "EMULATION_NO_CONTACT", "TOPOLOGY_NOT_REALIZED", "MECHANISM_FAIL", "RUN_INVALID")}
        attempted = len(selected)
        per_policy[policy] = {
            "attempted": attempted, **counts,
            "emulation_failure_rate": ((counts["EMULATION_NO_CONTACT"] + counts["TOPOLOGY_NOT_REALIZED"]) / attempted
                                       if attempted else None),
            "status": ("BLOCKED" if counts["MECHANISM_FAIL"] or counts["RUN_INVALID"]
                       else "PASS" if counts["MECHANISM_PASS"] >= minimum_passes else "INSUFFICIENT"),
            "runs": [r["run_id"] for r in selected]}
    excluded = [r["run_id"] for r in rows if r.get("topology") != topology or r.get("policy") not in POLICIES]
    gate = ("PASS" if all(p["status"] == "PASS" for p in per_policy.values())
            else "BLOCKED" if any(p["status"] == "BLOCKED" for p in per_policy.values())
            else "INSUFFICIENT")
    return {"schema_version": 1, "purpose": "gate3_relay_mechanism_repeatability",
            "criterion": {"topology": topology, "minimum_mechanism_passes_per_policy": minimum_passes,
                          "blocking_classes": sorted(BLOCKING),
                          "non_blocking_reported_classes": ["EMULATION_NO_CONTACT", "TOPOLOGY_NOT_REALIZED"]},
            "gate3_repeatability_status": gate, "per_policy": per_policy,
            "excluded_runs": excluded, "runs": rows,
            "scientific_eligibility": "INVALID",
            "scope": "Mechanism fidelity under emulation variability; not an effect estimate or figure input."}
