"""Emit ICDCS study manifests only. No privileged operations or subprocesses."""
import argparse
import json
import random
from pathlib import Path

CLIENTS = [f"sta{i}" for i in range(1, 17)]
VALIDATORS = [f"auth{i}" for i in range(1, 9)]
LOADS = (.25, .5, 1, 2, 3, 5)
SPEEDS = {"low": (.5, 2), "medium": (3, 5), "high": (8, 12), "mixed": (.5, 2)}
ENV = {"MESHPAY_DTN_CONTINUOUS_CONTACT": "1", "MESHPAY_DTN_EVENT_LOG": "0",
       "MESHPAY_DTN_FAIR_SWEEP": "0", "MESHPAY_DTN_INCREMENTAL_INVENTORY": "0",
       "MESHPAY_DTN_LEGACY_VACCINE_PRUNING": "0", "MESHPAY_PHASE1_CAPTURE": "0",
       "MESHPAY_PHASE1_DIAGNOSTICS": "1", "MESHPAY_ROUTER_TRACE_GZIP": "1"}
BASE = """python3 examples/meshpay_benchmark.py --routing epidemic --medium adhoc
--clients 16 --authorities 8 --wifi-mode ax5 --channel 36 --radio-model-version 2
--bw-mhz 20 --radio-aggregate-limit 16 --node-range 30 --propagation-exp 3.2
--area-width 200 --area-height 160 --settle-time 60 --warmup 5
--weight-epoch-size 10000 --max-voting-power-share 0.3 --max-bytes-per-exchange 262144
--max-store-bytes 0 --no-legacy-vaccine-pruning --trace --keep-debug-logs --no-clean""".split()


def case(seed, rate, *, speed="low", exchange=64, store=0, a=0, k=0,
         ranking=None, timed=False, selective=False):
    order = random.Random(seed * 1009 + 16).sample(CLIENTS, 16)
    if ranking is not None:
        if sorted(ranking) != sorted(CLIENTS):
            raise ValueError("prior ranking must be a permutation of all 16 clients")
        order = ranking
    actors = random.Random(f"authority-{seed}").sample(VALIDATORS, 8)[:a]
    profile = {"activation": "during_attack" if timed else "always",
               "behavior": "selective_withhold" if selective else "silent"}
    if selective:
        profile["parameters"] = {"sender_hosts": CLIENTS[:4]}
    return dict(seed=seed, rate=rate, duration=420 if timed else 120, drain=60,
                deadline=60, expected=int(rate * (420 if timed else 120)),
                speed=speed, exchange=exchange, store=store, relays=order[:k],
                placement="prior" if ranking is not None else "random",
                validators=actors, timed=timed, profile=profile if a else None)


def cases(suite, rate=None, rankings=None):
    if suite == "pilot":
        for load in LOADS:
            for seed in range(30, 33):
                yield case(seed, load)
        return
    if rate not in LOADS:
        raise ValueError("provide a pilot-supported rate for the study")
    for seed in range(20, 30):
        if suite == "honest":
            for speed in SPEEDS:
                yield case(seed, rate, speed=speed)
            for load in (.5, 1, 2, 5):
                for exchange in (64, 2):
                    for store in (0, 16):
                        if (load, exchange, store) != (rate, 64, 0):
                            yield case(seed, load, exchange=exchange, store=store)
        elif suite == "persistent":
            # Use the paired honest low-speed control from the honest suite.
            for k in (0, 1, 2, 4, 8):
                for a in range(4):
                    if a or k:
                        yield case(seed, rate, a=a, k=k)
            yield case(seed, rate, a=2, selective=True)
        elif suite == "prior":
            if not rankings or str(seed) not in rankings:
                raise ValueError(f"missing prior observation for seed {seed}")
            for k in (1, 2, 4, 8):
                yield case(seed, rate, k=k, ranking=rankings[str(seed)])
        elif suite == "transient":
            for a, k in [(0, 0), (0, 4), (2, 0), (2, 4), (3, 0)]:
                yield case(seed, rate, a=a, k=k, timed=True)
        else:
            raise ValueError(suite)


def manifest(root, index, spec):
    folder = root / f"run-{index:04d}"
    lo, hi = SPEEDS[spec["speed"]]
    relays = spec["relays"]
    options = {"seed": spec["seed"], "log-dir": folder, "duration": spec["duration"],
               "payment-rate": spec["rate"], "min-velocity": lo, "max-velocity": hi,
               "mobility-profile": "mixed_bimodal" if spec["speed"] == "mixed" else "uniform",
               "max-bundles-per-exchange": spec["exchange"], "max-store-bundles": spec["store"],
               "attack": "relay" if relays else "none"}
    cmd = BASE.copy()
    if spec["timed"] or relays:
        options.update(zip(("attack-tpre", "attack-tatk", "attack-tpost"),
                           (120, 120, 180) if spec["timed"] else (0, 120, 0)))
    if relays:
        options.update({"relay-policy": "drop_all", "relay-targets": ",".join(relays),
                        "attack-target-count": len(relays)})
        if not spec["timed"]:
            cmd.append("--relay-through-settle")
    if spec["validators"]:
        path = root / f"{folder.name}-actors.json"
        payload = {"authorities": {"selection": {"names": spec["validators"]},
                                   "profile": spec["profile"]}}
        path.write_text(json.dumps(payload, indent=2) + "\n")
        options["byzantine-config"] = path
    for name, value in options.items():
        cmd.extend(["--" + name, str(value)])
    return dict(spec, command=cmd, environment=ENV)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["pilot", "honest", "persistent", "prior", "transient"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--rate", type=float, choices=LOADS)
    parser.add_argument("--rankings", type=Path)
    args = parser.parse_args()
    if (args.suite == "pilot") != (args.rate is None):
        parser.error("--rate is required only for non-pilot suites")
    if (args.suite == "prior") != bool(args.rankings):
        parser.error("only prior requires --rankings")
    rankings = json.loads(args.rankings.read_text()) if args.rankings else None
    specs = list(cases(args.suite, args.rate, rankings))
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    rows = [manifest(root, i, spec) for i, spec in enumerate(specs)]
    (root / "manifest.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(f"Planned {len(rows)} runs in {root}. No emulations started.")


if __name__ == "__main__":
    main()
