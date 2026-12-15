"""Direct-only probes beside normal Epidemic traffic, one trial per client/authority pair."""
import argparse
import bisect
import gzip
import json
import math
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from meshpay.dtn.bundle import Bundle
from .encounter_analysis import write_csv

ENV = "MESHPAY_DIRECT_PROBE_BYTES"
SIZES = (459, 48000)
DEADLINES = (1, 5, 10, 30, 60)


def make_probe(src, dst, size, index):
    payload = {"app": "meshpay.probe", "sequence": index, "padding": ""}
    payload["padding"] = "x" * (size - len(json.dumps(payload)))
    bundle = Bundle.create(src, dst, payload, ttl=65)
    bundle.direct_only = True
    return bundle


def inject(runtime, config, size, stop):
    pairs = [(f"sta{i}", f"auth{j}") for i in range(1, config.clients+1)
             for j in range(1, config.authorities+1)]
    random.Random(config.seed).shuffle(pairs)
    start = time.monotonic()
    with (config.log_dir / "probes.jsonl").open("x") as stream:
        for i, (src, dst) in enumerate(pairs):
            when = start + 1 + i*(config.duration-5)/len(pairs)
            if stop.wait(max(0, when-time.monotonic())):
                return
            bundle = make_probe(src, dst, size, i)
            ack = runtime._send_control_message(src, {"type": "inject", "bundle": bundle.to_dict()})
            if ack.get("bundle_id") != bundle.bundle_id or not ack.get("stored"):
                raise RuntimeError(f"probe {i} was not stored: {ack}")
            stream.write(json.dumps(dict(bundle_id=bundle.bundle_id, src=src, dst=dst,
                                         size=size, ack_ns=time.monotonic_ns()))+"\n")
            stream.flush()


@contextmanager
def probe_session(runtime, config, trace_enabled):
    if not os.getenv(ENV):
        yield
        return
    size = int(os.environ[ENV])
    if (size not in SIZES or not trace_enabled or config.routing != "epidemic"
            or config.duration < 10 or config.settle_time < 60
            or os.getenv("MESHPAY_PHASE1_DIAGNOSTICS") != "1"):
        raise ValueError("Direct probes require traced Epidemic, position sampling and 60 s follow-up")
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(inject, runtime, config, size, stop)
        try:
            yield
            future.result()
        finally:
            stop.set()


def analyze(path):
    cfg = json.loads((path/"benchmark_config.json").read_text())
    probes = list(map(json.loads, (path/"probes.jsonl").read_text().splitlines()))
    trials = {p["bundle_id"]: p for p in probes}
    pairs = {(f"sta{i}", f"auth{j}") for i in range(1,cfg["clients"]+1)
             for j in range(1,cfg["authorities"]+1)}
    if (len(trials) != len(probes) or len(probes) != len(pairs)
            or {(p["src"],p["dst"]) for p in probes} != pairs):
        raise ValueError(f"incomplete probe schedule in {path}")
    samples = list(map(json.loads, (path/"phase1_positions.jsonl").read_text().splitlines()))
    times = [s["monotonic_ns"] for s in samples]
    if not times or any(not 0 < b-a < 1.5e9 for a,b in zip(times,times[1:])):
        raise ValueError("incomplete position sampling")
    last_exchange = {}
    last_beacon = {}
    seen = set()
    for trace in (path/"traces").glob("router-*.jsonl*"):
        ended = False
        with (gzip.open if trace.suffix == ".gz" else open)(trace, "rt") as stream:
            for line in stream:
                e = json.loads(line)
                event, node, t = e["event"], e["node"], e["monotonic_ns"]
                if event == "trace_ended":
                    ended = True
                    seen.add(node)
                if event in ("exchange", "incoming_exchange"):
                    last_exchange[node, e["peer"]] = t
                if event == "beacon_received":
                    last_beacon[node, e["peer"]] = t
                p = trials.get(e.get("bundle_id"))
                if not p:
                    continue
                src, dst = p["src"], p["dst"]
                if node not in (src,dst):
                    raise ValueError("probe reached a relay")
                if event == "created":
                    if node != src or e["size_bytes"] != p["size"]:
                        raise ValueError("unexpected source or size")
                    p["created"] = t
                    p["recent"] = t-last_exchange.get((src,dst),-10**20) <= 5e9
                    beacon = last_beacon.get((src,dst))
                    p["beacon_age"] = (t-beacon)/1e9 if beacon else None
                elif event == "direct_batch_written":
                    p.setdefault("batch_bytes", e["batch_bytes"])
                    p.setdefault("session_round", e["session_round"])
                elif event == "bundle_forward_attempted":
                    if node != src or e["peer"] != dst:
                        raise ValueError("attempted relay")
                    p.setdefault("attempt", t)
                elif event == "delivered":
                    if node != dst or e["hops"] != [src,dst]:
                        raise ValueError("non-direct path")
                    p.setdefault("receipt", t)
        if not ended:
            raise ValueError(f"incomplete trace {trace}")
    if seen != {n for pair in pairs for n in pair}:
        raise ValueError("missing router trace")
    rows = []
    for bid,p in trials.items():
        t = p["created"]
        if times[-1] < t+60e9:
            raise ValueError("incomplete 60 s observation")
        def separation(at, lookback=0):
            i = bisect.bisect_right(times,at)-1
            if i < 0 or at-times[i] > 1.5e9:
                raise ValueError("position unavailable")
            if i < lookback:
                raise ValueError("missing position history")
            xy = samples[i-lookback]["positions"]
            return math.dist(xy[p["src"]][:2],xy[p["dst"]][:2])
        delay = (p.get("receipt",math.inf)-t)/1e9
        if delay < 0 or (math.isfinite(delay) and "attempt" not in p):
            raise ValueError("inconsistent probe timeline")
        rows.append(dict(seed=cfg["seed"], payload_bytes=p["size"], bundle_id=bid,
                         src=p["src"], dst=p["dst"], initial_m=separation(t),
                         closing_mps=(separation(t,5)-separation(t))/5,
                         recent_exchange=p["recent"],
                         beacon_age_s=p["beacon_age"], first_batch_bytes=p.get("batch_bytes"),
                         first_session_round=p.get("session_round"),
                         attempt_s=(p["attempt"]-t)/1e9 if "attempt" in p else None,
                         attempt_m=separation(p["attempt"]) if "attempt" in p else None,
                         receipt_m=separation(p["receipt"]) if delay<=60 else None,
                         delivery_s=delay if delay<=60 else None))
    write_csv(path/"probe_trials.csv", rows)
    return rows

def summarize(rows):
    results = []
    for size in SIZES:
        group = [r for r in rows if r["payload_bytes"] == size]
        for seed in [*sorted({r["seed"] for r in group}), "pooled"]:
            cohort = [r for r in group if seed == "pooled" or r["seed"] == seed]
            for label, inside in [("inside", True), ("outside", False)]:
                subset = [r for r in cohort if (r["initial_m"] <= 30) == inside]
                if not subset:
                    continue
                for t in DEADLINES:
                    hits = sum(r["delivery_s"] is not None and r["delivery_s"] <= t
                               for r in subset)
                    results.append(dict(payload_bytes=size, seed=seed, initial=label,
                                        deadline_s=t, n=len(subset), delivered=hits,
                                        fraction=hits/len(subset)))
    return results


def validate_probes(rows):
    """Direct-only interval probabilities. Hold out both sizes of each seed together."""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit

    design = np.array([[1., (r["initial_m"]-30)/10, r["recent_exchange"],
                        r["closing_mps"], r["payload_bytes"] == 48000] for r in rows])
    delay = np.array([r["delivery_s"] if r["delivery_s"] is not None else math.inf for r in rows])
    seeds = np.array([r["seed"] for r in rows])
    output = []
    for seed in sorted(set(seeds)):
        test = seeds == seed
        survival = np.ones(test.sum())
        first = 0
        for end in DEADLINES:
            train = (~test) & (delay > first)
            x, y = design[train], (delay[train] <= end).astype(float)
            def loss(beta):
                logits = x @ beta
                penalty = beta.copy()
                penalty[0] = 0
                return (np.sum(np.logaddexp(0, logits)-y*logits) + .5*penalty@penalty,
                        x.T@(expit(logits)-y)+penalty)
            if y.size and y.min() != y.max():
                fit = minimize(loss, np.zeros(design.shape[1]), jac=True, method="L-BFGS-B")
                if not fit.success:
                    raise RuntimeError(fit.message)
                survival *= expit(-design[test] @ fit.x)
            elif y.size:
                survival *= 1-y[0]
            for size in SIZES:
                for label, inside in [("inside", True), ("outside", False)]:
                    mask = ((design[test,4] == (size == 48000)) &
                            ((design[test,1] <= 0) == inside))
                    if mask.any():
                        output.append(dict(seed=seed, payload_bytes=size, initial=label,
                                           deadline_s=end, n=int(mask.sum()),
                                           predicted=1-survival[mask].mean(),
                                           measured=(delay[test][mask]<=end).mean()))
            first = end
    return output


def main():
    from .meshpay_replication import main as launch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--analyze-only", action="store_true")
    args = parser.parse_args()
    root = args.output_root
    rows = []
    previous = os.environ.get(ENV)
    try:
        for size in SIZES:
            os.environ[ENV] = str(size)
            for seed in range(20,25):
                folder = root / f"bytes_{size}" / f"seed_{seed}"
                print(f"Direct probes, {size} bytes, seed {seed}", flush=True)
                if not args.analyze_only:
                    launch(["--output-root", str(folder), "--seeds", str(seed)]
                           + (["--dry-run"] if args.dry_run else [])
                           + (["--resume"] if args.resume else []))
                if args.dry_run:
                    continue
                path = folder / f"mobile2_seed{seed}"
                trials = analyze(path)
                if any(r["seed"] != seed or r["payload_bytes"] != size for r in trials):
                    raise ValueError(f"mismatched run {path}")
                rows.extend(trials)
                write_csv(root/"probe_cdf.csv", summarize(rows))
        if rows:
            write_csv(root/"probe_validation.csv", validate_probes(rows))
    finally:
        if previous is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = previous


if __name__ == "__main__":
    main()

