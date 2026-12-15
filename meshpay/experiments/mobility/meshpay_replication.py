"""Launch fresh MeshPay mobile2 runs from a recorded matched-run manifest."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
from pathlib import Path


def build_command(manifest, seed, run_dir):
    command = list(manifest["command"])
    for flag, value in (("--seed", seed), ("--log-dir", run_dir)):
        index = command.index(flag) + 1
        command[index] = str(value)
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, default=Path(
        "results/pr2_tcpcl_20261207_232100/mobile2/manifest.json"))
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[25, 26, 27, 28, 29])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if len(args.seeds) != len(set(args.seeds)):
        parser.error("seeds must be unique")
    manifest = json.loads(args.source_manifest.read_text())
    output_root = args.output_root.resolve()
    env_values = manifest["instrumentation"]["effective_relevant_environment"]
    env = os.environ.copy()
    if "MESHPAY_DIRECT_PROBE_BYTES" in env:
        env_values = {**env_values, "MESHPAY_DIRECT_PROBE_BYTES": env["MESHPAY_DIRECT_PROBE_BYTES"]}
    env.update({key: str(value) for key, value in env_values.items() if value is not None})
    commands = [(seed, build_command(manifest, seed, output_root / f"mobile2_seed{seed}"))
                for seed in args.seeds]
    if args.dry_run:
        print("Relevant environment:", json.dumps(env_values, indent=2))
        for seed, command in commands:
            print(f"seed {seed}: {shlex.join(command)}")
        return
    output_root.mkdir(parents=True, exist_ok=args.resume)
    (output_root / "campaign.json").write_text(json.dumps({
        "source_manifest": str(args.source_manifest.resolve()),
        "source_commit": manifest.get("source_commit"),
        "source_configuration_sha256": manifest.get("configuration_sha256"),
        "seeds": args.seeds,
        "commands": [command for _, command in commands],
        "environment": env_values,
    }, indent=2) + "\n")
    for seed, command in commands:
        run_dir = output_root / f"mobile2_seed{seed}"
        positions = run_dir / "phase1_positions.jsonl"
        benchmark = run_dir / "benchmark.json"
        if run_dir.exists():
            if args.resume and positions.exists() and benchmark.exists():
                print(f"seed {seed}: already complete", flush=True)
                continue
            raise FileExistsError(f"existing incomplete run needs inspection: {run_dir}")
        print(f"seed {seed}: starting {shlex.join(command)}", flush=True)
        log_path = output_root / f"seed_{seed}.launcher.log"
        with log_path.open("w") as log:
            completed = subprocess.run(command, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, check=False)
        samples = sum(1 for _ in positions.open()) if positions.exists() else 0
        result = {"seed": seed, "exit_code": completed.returncode,
                  "position_samples": samples, "benchmark_present": benchmark.exists(),
                  "launch_log": str(log_path)}
        (output_root / f"seed_{seed}.launch_status.json").write_text(
            json.dumps(result, indent=2) + "\n")
        if completed.returncode != 0 or samples < 180 or not benchmark.exists():
            raise RuntimeError(f"seed {seed} did not complete with usable positions: {result}")
        print(f"seed {seed}: complete, {samples} position samples", flush=True)


if __name__ == "__main__":
    main()
