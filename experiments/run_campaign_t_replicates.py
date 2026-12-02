"""Resume verified Campaign T replicates after the host is free (requires root)."""
import fcntl
import json
import os
import subprocess
import sys
import time

from experiments import campaign_t_evidence as evidence
from experiments import run_btvn_liveness_suite as suite


def main():
    if os.geteuid() != 0:
        sys.exit("Mininet-WiFi requires sudo")
    root = evidence.CAMPAIGN
    with (root / ".replicates.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        waiting = False
        while True:
            processes = subprocess.check_output(["ps", "-eo", "comm=,args="], text=True)
            if not any(line.lstrip().startswith(("python", "sudo ")) and
                       any(name in line for name in ("btvn_load_stress benign", "btvn_load_stress pilot",
                                                     "run_btvn_liveness_suite", "meshpay_benchmark.py"))
                       for line in processes.splitlines()):
                break
            if not waiting:
                print("Waiting for the active emulation to finish.", flush=True)
                waiting = True
            time.sleep(30)
        baseline = suite.load_baseline_config(suite.DEFAULT_BASELINE)
        specs = [s for s in suite.build_campaign_specs() if s.campaign == "T"]
        specs.sort(key=lambda s: (s.payment_rate, s.authorities + s.clients), reverse=True)
        for seed in (20, 21, 22):
            for spec in specs:
                run = root / "t" / f"{spec.case_id}_seed{seed}"
                if not run.exists() or not suite._case_passed(run, spec):
                    result = suite.execute_case(spec, seed, root, baseline,
                        retain_router_traces=(spec.clients == 24 and spec.authorities == 8
                                              and spec.payment_rate in (1, 5)))
                    if result["status"] not in ("PASS", "SKIPPED_PASS"):
                        sys.exit(f"Run failed: {run}")
                evidence.audit(run, spec, seed, baseline)
                evidence.compress_payment_trace(run)
                samples = [json.loads(line)["disk_free_bytes"] for line in
                           (run / "host_resources.jsonl").read_text().splitlines()]
                storage = dict(sampled_peak_filesystem_growth_bytes=samples[0]-min(samples),
                               retained_file_bytes=sum(p.stat().st_size for p in run.rglob("*") if p.is_file()))
                record = run / "campaign_t_disk.json"
                if not record.exists():
                    suite.write_new_json(record, storage)
                print(run.name, storage, flush=True)
        subprocess.run([sys.executable, "-m", "experiments.campaign_t_evidence"], check=True)


if __name__ == "__main__":
    main()
