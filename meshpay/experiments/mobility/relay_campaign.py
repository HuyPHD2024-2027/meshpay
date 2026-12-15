"""Resumable, paired mobile2 campaign. Run from repository root."""
import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
from statistics import median

from .forecast import SEEDS, run
from .meshpay_replication import build_command
from .predict import COUNTS, targets


def plan(root, seed, k, placement=0):
    source = json.loads((run(20)/"manifest.json").read_text())
    folder = root/f"p{placement}_k{k}_seed{seed}"
    cmd = build_command(source,seed,folder)
    cmd[1] = str(Path("examples/meshpay_benchmark.py").resolve())
    names = [f"sta{i+1}" for i in targets(seed,k,placement)]
    if names:
        cmd[cmd.index("--attack")+1] = "relay"
        cmd.extend(["--relay-through-settle","--relay-policy","drop_all","--relay-targets",",".join(names),
                    "--attack-target-count",str(k),"--attack-tpre","0","--attack-tatk","120","--attack-tpost","0"])
    return dict(seed=seed,k=k,placement=placement,targets=names,command=cmd,
                environment=source["instrumentation"]["effective_relevant_environment"],
                baseline=source["configuration_sha256"])


def validate(folder, names):
    report = json.loads((folder/"benchmark.json").read_text())
    if report.get("run_valid") is False:
        raise ValueError("Benchmark marked invalid")
    timing = report["timing"]
    t = timing["started_at"]
    if timing["ended_at"]-t < 180 or timing["traffic_ended_at"]-t < 120:
        raise ValueError("Short observation")
    actors = json.loads((folder/"byzantine_metadata.json").read_text())
    weights = actors["authorities"]["weights"]
    if len(weights)!=8 or len(set(weights.values()))!=1 or actors["authorities"]["byzantine"]:
        raise ValueError("Unexpected committee")
    created, confirmed, sources = {}, {}, set()
    signatures = 0
    with (folder/"payment.log").open() as f:
        for e in map(json.loads,f):
            if e["event"] in {"attack_failed","attack_cleanup_failed"}:
                raise ValueError(e)
            if e["event"]=="authority_signed_transfer":
                signatures += 1
            if e["event"]=="payment_created":
                created[e["order_id"]] = e["time"]-t
                sources.add(e["sender_host"])
            if e["event"]=="confirmation_created" and e["time"] <= t+180:
                confirmed.setdefault(e["order_id"],e["time"]-t)
    if len(created)!=240 or max(created.values())>120 or not set(names)<=sources:
        raise ValueError("Incomplete workload or missing target submissions")
    if not names and not signatures and confirmed:
        raise ValueError("Missing authority instrumentation")
    if names:
        meta = json.loads((folder/"attack_metadata.json").read_text())
        if set(meta["targets"])!=set(names) or meta["relay_policy_active"] or not meta["relay_through_settle"]:
            raise ValueError("Target or cleanup mismatch")
    suppressed = {}
    for node in names:
        changes, drops = [], 0
        with gzip.open(folder/"traces"/f"router-{node}.jsonl.gz") as f:
            for line in f:
                if b'"event":"relay_' not in line:
                    continue
                e = json.loads(line)
                if e["event"] in {"relay_policy_active","relay_policy_inactive"}:
                    changes.append((e["event"],e["time"],e["policy"]))
                if e["event"]=="relay_bundle_suppressed" and t<=e["time"]<=t+180:
                    drops += 1
        if (len(changes)!=2 or changes[0][0]!="relay_policy_active" or changes[0][1]>t
                or changes[0][2]!="drop_all" or changes[1][0]!="relay_policy_inactive"
                or changes[1][1]<timing["ended_at"] or not drops):
            raise ValueError(f"Unverified refusal at {node}: {changes}, {drops} drops")
        suppressed[node] = drops
    delays = [v-created[i] for i,v in confirmed.items()]
    return dict(completed=len(delays),early=sum(d<=60 for d in delays),
                median=median(delays) if delays else None,suppressed=suppressed,delays=delays,signatures=signatures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--stop-after-pilot",action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    root.mkdir(exist_ok=args.resume,parents=True)
    manifest = [plan(root,s,k) for k in COUNTS for s in SEEDS]
    path = root/"matrix.json"
    if path.exists() and json.loads(path.read_text())!=manifest:
        raise ValueError("Changed configuration")
    path.write_text(json.dumps(manifest,indent=2))
    print("25 initial runs. Free GiB",shutil.disk_usage(root).free/2**30)
    if args.dry_run:
        return
    if os.geteuid():
        raise PermissionError("Mininet requires root")
    rows = []
    def run_one(seed,k,p=0):
        cfg = plan(root,seed,k,p)
        label = f"p{p}_k{k}_seed{seed}"
        folder = root/label
        spec = root/(label+".json")
        if folder.exists():
            if not args.resume or json.loads(spec.read_text())!=cfg:
                raise ValueError(f"Refusing to overwrite {folder}")
        else:
            if shutil.disk_usage(root).free < 600*2**20:
                raise OSError("Insufficient free space for next run")
            spec.write_text(json.dumps(cfg,indent=2))
            with (root/(label+".log")).open("w") as log:
                subprocess.run(cfg["command"],env={**os.environ,**cfg["environment"]},
                               stdout=log,stderr=subprocess.STDOUT,check=True)
        result = validate(folder,cfg["targets"])
        rows.append(dict(seed=seed,k=k,placement=p,**result))
        (root/"live.json").write_text(json.dumps(rows,indent=2))
        if not k and not result["completed"]:
            raise ValueError("Control has zero confirmations, inspect baseline")
        return result

    def group(k,p=0):
        for seed in SEEDS:
            run_one(seed,k,p)
        total = [sum(r[key] for r in rows[-5:]) for key in ("completed","early")]
        if not k:
            if not all(total):
                raise ValueError("Undefined retention denominator")
            return total
        return [v/b for v,b in zip(total,base)]

    base = group(0)
    if args.stop_after_pilot:
        pilot_seed, pilot_k = SEEDS[0], COUNTS[1]
        pilot = run_one(pilot_seed,pilot_k,0)
        free_gib = shutil.disk_usage(root).free/2**30
        print(f"Pilot stop: controls completed={base[0]}/1200 ({base[0]/900:.4f} TPS), "
              f"early={base[1]}/1200; p0_k{pilot_k}_seed{pilot_seed} completed={pilot['completed']}/240, "
              f"early={pilot['early']}/240, median={pilot['median']}, suppressed={pilot['suppressed']}; "
              f"free_gib={free_gib:.2f}")
        return
    ratios = {k:group(k) for k in COUNTS[1:]}
    fail = next((k for k,r in ratios.items() if min(r)<.9),None)
    if fail:
        for k in range(1,fail):
            if k not in ratios:
                ratios[k] = group(k)
            if min(ratios[k])<.9:
                fail = k
                break
        for k in range(max(1,fail-1),fail+1):
            for p in (1,2):
                ratios[f"{k}_p{p}"] = group(k,p)
    boundary = dict(first_failure=fail,retention=ratios)
    if fail:
        # Keep the primary boundary separate from placement robustness.
        def robust(k):
            return k == 0 or all(min(ratios[key]) >= .9 for key in (k,f"{k}_p1",f"{k}_p2"))
        boundary["last_passing_primary"] = fail-1
        boundary["previous_passes_all_placements"] = robust(fail-1)
        boundary["failure_repeats"] = all(min(ratios[f"{fail}_p{p}"]) < .9 for p in (1,2))
    (root/"boundary.json").write_text(json.dumps(boundary,indent=2))


if __name__=="__main__":
    main()
