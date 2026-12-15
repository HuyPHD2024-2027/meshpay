"""Resumable ICDCS Track 1 Epidemic-only large-scale emulation campaign (Sweeps S1-S5).

Run from repository root:
    python3 -m meshpay.experiments.mobility.icdcs_campaign --sweep all --dry-run
    sudo python3 -m meshpay.experiments.mobility.icdcs_campaign --sweep all --resume
"""
import argparse
import gzip
import json
import os
import random
import shutil
import subprocess
from pathlib import Path
from statistics import median

from meshpay.payments.byzantine_nodes.byzantine_profiles import load_byzantine_plan
from .forecast import SEEDS, run
from .meshpay_replication import build_command

SWEEP_DIRS = {
    "s1": "icdcs_s1_const_density_scale",
    "s2": "icdcs_s2_density_n48",
    "s3": "icdcs_s3_committee_n48",
    "s4": "icdcs_s4_joint_byzantine_n48",
    "s5": "icdcs_s5_equivocation_n48",
}

PAYMENT_RATE = 1.0
EXPECTED_CREATED = 120


def nested_targets(seed: int, clients: int, k: int) -> list[str]:
    if k <= 0:
        return []
    order = random.Random(seed * 1009 + clients).sample(range(clients), clients)
    return [f"sta{i + 1}" for i in order[:k]]


def _set_flag(cmd: list[str], flag: str, value: str) -> None:
    if flag in cmd:
        cmd[cmd.index(flag) + 1] = value
    else:
        cmd.extend([flag, value])


def byzantine_payload(fa: int, auth_behavior: str, double_spend: bool) -> dict | None:
    if fa <= 0 and not double_spend:
        return None
    payload: dict = {}
    if fa > 0:
        payload["authorities"] = {
            "selection": {"count": fa},
            "profile": {"behavior": auth_behavior, "activation": "always"},
        }
    if double_spend:
        payload["users"] = {
            "selection": {"count": 1},
            "profile": {"behavior": "double_spend", "activation": "always"},
        }
    return payload


def build_specs(sweep: str) -> list[dict]:
    specs: list[dict] = []
    if sweep == "s1":
        # Constant density rho = 7.5 nodes/ha, |A_e| = 8
        for clients, w, h in ((16, 200, 160), (40, 283, 226), (56, 327, 261)):
            for pct in (0, 12.5, 25, 50):
                k = round(clients * pct / 100)
                for seed in SEEDS:
                    specs.append(dict(
                        sweep="s1", label=f"n{clients + 8}_k{k}_seed{seed}",
                        seed=seed, clients=clients, authorities=8,
                        area_width=w, area_height=h,
                        k=k, pct=pct, fa=0, auth_behavior="honest", double_spend=False,
                    ))
    elif sweep == "s2":
        # Fixed N = 48 (40 clients, 8 authorities), varying arena size (reuses 283x226 from S1)
        for tag, w, h in (("sparse", 400, 320), ("dense", 200, 160)):
            for pct in (0, 12.5, 25, 50):
                k = round(40 * pct / 100)
                for seed in SEEDS:
                    specs.append(dict(
                        sweep="s2", label=f"{tag}_k{k}_seed{seed}",
                        seed=seed, clients=40, authorities=8,
                        area_width=w, area_height=h,
                        k=k, pct=pct, fa=0, auth_behavior="honest", double_spend=False,
                    ))
    elif sweep == "s3":
        # Fixed N = 48, 283x226 m (rho = 7.5 nodes/ha), varying authority share (reuses |A_e|=8 from S1)
        for authorities, clients in ((4, 44), (12, 36), (16, 32)):
            for pct in (0, 25, 50):
                k = round(clients * pct / 100)
                for seed in SEEDS:
                    specs.append(dict(
                        sweep="s3", label=f"a{authorities}_k{k}_seed{seed}",
                        seed=seed, clients=clients, authorities=authorities,
                        area_width=283, area_height=226,
                        k=k, pct=pct, fa=0, auth_behavior="honest", double_spend=False,
                    ))
    elif sweep == "s4":
        # Anchor N = 48 (40 clients, 8 authorities, 283x226 m), 2D (f_a, f_B) grid (reuses f_a=0 from S1)
        for fa in (1, 2, 3):
            for pct in (0, 12.5, 25):
                k = round(40 * pct / 100)
                for seed in SEEDS:
                    specs.append(dict(
                        sweep="s4", label=f"fa{fa}_k{k}_seed{seed}",
                        seed=seed, clients=40, authorities=8,
                        area_width=283, area_height=226,
                        k=k, pct=pct, fa=fa, auth_behavior="silent", double_spend=False,
                    ))
    elif sweep == "s5":
        # Anchor N = 48 (40 clients, 8 authorities, 283x226 m), safety verification under equivocation
        for fa in (1, 2):
            for seed in SEEDS:
                specs.append(dict(
                    sweep="s5", label=f"eq_fa{fa}_seed{seed}",
                    seed=seed, clients=40, authorities=8,
                    area_width=283, area_height=226,
                    k=0, pct=0, fa=fa, auth_behavior="equivocate", double_spend=True,
                ))
    else:
        raise ValueError(f"Unknown sweep: {sweep}")
    return specs


def plan_run(sweep_root: Path, spec: dict, source: dict) -> dict:
    label = spec["label"]
    folder = sweep_root / label
    cmd = build_command(source, spec["seed"], folder)
    cmd[1] = str(Path("examples/meshpay_benchmark.py").resolve())
    _set_flag(cmd, "--clients", str(spec["clients"]))
    _set_flag(cmd, "--authorities", str(spec["authorities"]))
    _set_flag(cmd, "--area-width", str(spec["area_width"]))
    _set_flag(cmd, "--area-height", str(spec["area_height"]))
    _set_flag(cmd, "--payment-rate", str(PAYMENT_RATE))

    names = nested_targets(spec["seed"], spec["clients"], spec["k"])
    if names:
        _set_flag(cmd, "--attack", "relay")
        cmd.extend([
            "--relay-through-settle", "--relay-policy", "drop_all",
            "--relay-targets", ",".join(names),
            "--attack-target-count", str(spec["k"]),
            "--attack-tpre", "0", "--attack-tatk", "120", "--attack-tpost", "0",
        ])

    byz = byzantine_payload(spec["fa"], spec["auth_behavior"], spec["double_spend"])
    byz_path = sweep_root / f"{label}_byzantine.json"
    if byz is not None:
        byz_path.write_text(json.dumps(byz, indent=2), encoding="utf-8")
        load_byzantine_plan(byz_path)
        _set_flag(cmd, "--byzantine-config", str(byz_path))

    return dict(
        **spec,
        targets=names,
        byzantine_config=(str(byz_path) if byz is not None else None),
        command=cmd,
        environment=source["instrumentation"]["effective_relevant_environment"],
        baseline=source["configuration_sha256"],
    )


def validate_run(folder: Path, spec: dict, names: list[str]) -> dict:
    report = json.loads((folder / "benchmark.json").read_text())
    if report.get("run_valid") is False:
        raise ValueError(f"{folder.name}: benchmark marked invalid")
    timing = report["timing"]
    t0 = timing["started_at"]
    if timing["ended_at"] - t0 < 180 or timing["traffic_ended_at"] - t0 < 120:
        raise ValueError(f"{folder.name}: short observation window")

    actors = json.loads((folder / "byzantine_metadata.json").read_text())
    if len(actors["authorities"]["weights"]) != spec["authorities"]:
        raise ValueError(f"{folder.name}: unexpected authority count")
    if len(actors["authorities"]["byzantine"]) != spec["fa"]:
        raise ValueError(f"{folder.name}: unexpected Byzantine authority count")

    safety_file = folder / "byzantine_safety.json"
    conflicting = 0
    if safety_file.exists():
        safety = json.loads(safety_file.read_text())
        conflicting = int(safety.get("conflicting_certificates", 0))
        if conflicting != 0:
            raise ValueError(f"{folder.name}: SAFETY VIOLATION conflicting_certificates={conflicting}")

    created, confirmed, sources = {}, {}, set()
    with (folder / "payment.log").open() as f:
        for line in f:
            e = json.loads(line)
            if e["event"] in {"attack_failed", "attack_cleanup_failed"}:
                raise ValueError(e)
            if e["event"] == "payment_created":
                created[e["order_id"]] = e["time"] - t0
                sources.add(e["sender_host"])
            if e["event"] == "confirmation_created" and e["time"] <= t0 + 180:
                confirmed.setdefault(e["order_id"], e["time"] - t0)

    if len(created) != EXPECTED_CREATED or max(created.values()) > 120 or not set(names) <= sources:
        raise ValueError(f"{folder.name}: incomplete workload ({len(created)}/{EXPECTED_CREATED}) or missing target submissions")

    suppressed = {}
    for node in names:
        drops = 0
        with gzip.open(folder / "traces" / f"router-{node}.jsonl.gz") as f:
            for line in f:
                if b'"relay_bundle_suppressed"' in line:
                    e = json.loads(line)
                    if t0 <= e["time"] <= t0 + 180:
                        drops += 1
        if drops == 0:
            raise ValueError(f"{folder.name}: zero suppressed bundles logged at {node}")
        suppressed[node] = drops

    delays = [v - created[i] for i, v in confirmed.items()]
    return dict(
        label=spec["label"], seed=spec["seed"], clients=spec["clients"],
        authorities=spec["authorities"], area_width=spec["area_width"], area_height=spec["area_height"],
        k=spec["k"], pct=spec["pct"], fa=spec["fa"], auth_behavior=spec["auth_behavior"],
        completed=len(delays), early=sum(d <= 60 for d in delays),
        tps=len(delays) / 180.0, timely_frac=sum(d <= 60 for d in delays) / float(EXPECTED_CREATED),
        median=(median(delays) if delays else None),
        conflicting_certificates=conflicting, suppressed=suppressed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sweep", choices=["s1", "s2", "s3", "s4", "s5", "all"], required=True)
    parser.add_argument("--root", type=Path, default=Path("results"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    source = json.loads((run(20) / "manifest.json").read_text())
    sweeps = ["s1", "s2", "s3", "s4", "s5"] if args.sweep == "all" else [args.sweep]
    total_runs = 0

    for sw in sweeps:
        sweep_root = (args.root / SWEEP_DIRS[sw]).resolve()
        sweep_root.mkdir(parents=True, exist_ok=True)
        manifest = [plan_run(sweep_root, sp, source) for sp in build_specs(sw)]
        (sweep_root / "matrix.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        total_runs += len(manifest)
        free_gib = shutil.disk_usage(sweep_root).free / 2**30
        print(f"[{sw}] {len(manifest)} runs planned in {sweep_root} (free: {free_gib:.2f} GiB)")

    if args.dry_run:
        print(f"Dry-run OK: {total_runs} total runs validated across {sweeps}.")
        return
    if os.geteuid():
        raise PermissionError("Mininet-WiFi requires root (run with sudo).")

    for sw in sweeps:
        sweep_root = (args.root / SWEEP_DIRS[sw]).resolve()
        manifest = json.loads((sweep_root / "matrix.json").read_text())
        results = []
        for cfg in manifest:
            label = cfg["label"]
            folder = sweep_root / label
            spec_file = sweep_root / f"{label}.json"
            if folder.exists():
                if not args.resume:
                    raise ValueError(f"Refusing to overwrite {folder} without --resume")
            else:
                if shutil.disk_usage(sweep_root).free < 600 * 2**20:
                    raise OSError("Insufficient free disk space (< 600 MiB)")
                spec_file.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
                with (sweep_root / f"{label}.log").open("w") as log:
                    subprocess.run(
                        cfg["command"],
                        env={**os.environ, **cfg["environment"]},
                        stdout=log, stderr=subprocess.STDOUT, check=True,
                    )
            results.append(validate_run(folder, cfg, cfg["targets"]))
            (sweep_root / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"[{sw}] Completed {len(results)}/{len(manifest)} runs -> {sweep_root / 'summary.json'}")


if __name__ == "__main__":
    main()
