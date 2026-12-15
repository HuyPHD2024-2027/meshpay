"""Record RandomDirection positions without starting payment or routing processes."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
from pathlib import Path


# RandomDirection divides node min_v/max_v by 10 and advances every 0.5 s.
# Wall-clock speed = configured_velocity / 10 / 0.5 = configured_velocity / 5.
MININET_VELOCITY_FACTOR = 5


def position(node):
    # Mobility.set_pos writes node.position, not node.params["position"].
    value = getattr(node, "position", None)
    try:
        if isinstance(value, str):
            xy = [float(v) for v in value.split(",")[:2]]
        else:
            xy = [float(v) for v in value[:2]]
        return xy if len(xy) == 2 and all(math.isfinite(v) for v in xy) else None
    except (TypeError, ValueError, IndexError):
        return None


def validate_speed(samples, names, minimum, maximum, duration, interval):
    if len(samples) < max(3, int(duration / interval * 0.98)):
        raise ValueError("position sample coverage below 98%")
    speeds = {name: [] for name in names}
    for previous, current in zip(samples, samples[1:]):
        dt = current["monotonic_s"] - previous["monotonic_s"]
        if not 0 < dt <= interval * 1.5:
            continue
        for name in names:
            a, b = previous["positions"].get(name), current["positions"].get(name)
            if a is not None and b is not None:
                speeds[name].append(math.dist(a, b) / dt)
    result = {}
    for name, values in speeds.items():
        if len(values) < (len(samples) - 1) * 0.95:
            raise ValueError(f"insufficient valid position steps for {name}")
        values.sort()
        median = values[len(values) // 2]
        # Half-second movement ticks and one-second samples allow tick phase jitter.
        if not minimum * 0.75 <= median <= maximum * 1.25:
            raise ValueError(f"{name} measured median speed {median:.3f} m/s outside requested band")
        result[name] = {"median_mps": median, "steps": len(values)}
    return result


def resolved_config(args, seed, names):
    config = {key: str(value) if isinstance(value, Path) else value
              for key, value in vars(args).items()}
    config.update(seed=seed, nodes=names, mobility_model="RandomDirection",
                  mininet_velocity_factor=MININET_VELOCITY_FACTOR, movement_tick_s=0.5,
                  requested_speed_units="wall_clock_mps")
    return config


def run_seed(args, seed, root):
    from mn_wifi.net import Mininet_wifi

    run_dir = root / f"seed_{seed}"
    run_dir.mkdir(parents=True, exist_ok=False)
    names = [f"sta{i}" for i in range(1, 17)] + [f"auth{i}" for i in range(1, 9)]
    config = resolved_config(args, seed, names)
    (run_dir / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    (run_dir / "source_revision.txt").write_text(revision.stdout.strip() + "\n")
    net = Mininet_wifi()
    samples = []
    status = {"valid": False, "seed": seed}
    try:
        nodes = []
        for index, name in enumerate(names, 1):
            nodes.append(net.addStation(name, ip=f"10.0.0.{index}/24", range=args.radius_m,
                                        min_x=0, max_x=args.area_width_m,
                                        min_y=0, max_y=args.area_height_m,
                                        min_v=args.speed_min_mps * MININET_VELOCITY_FACTOR,
                                        max_v=args.speed_max_mps * MININET_VELOCITY_FACTOR))
        net.configureNodes()
        net.setMobilityModel(time=0, model="RandomDirection", seed=seed,
                             max_x=args.area_width_m, max_y=args.area_height_m)
        net.build()
        start = time.monotonic()
        with (run_dir / "positions.jsonl").open("w") as stream:
            count = math.ceil(args.duration_s / args.sample_interval_s)
            for tick in range(count + 1):
                target = start + min(tick * args.sample_interval_s, args.duration_s)
                if target > time.monotonic():
                    time.sleep(target - time.monotonic())
                now = time.monotonic()
                sample = {"elapsed_s": now - start, "monotonic_s": now,
                          "positions": {name: position(node) for name, node in zip(names, nodes)}}
                samples.append(sample)
                stream.write(json.dumps(sample) + "\n")
                stream.flush()
        status["speed_check"] = validate_speed(samples, names, args.speed_min_mps,
                                                args.speed_max_mps, args.duration_s,
                                                args.sample_interval_s)
        status["valid"] = True
    except Exception as exc:
        status["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        status["samples"] = len(samples)
        (run_dir / "status.json").write_text(json.dumps(status, indent=2) + "\n")
        net.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    parser.add_argument("--duration-s", type=float, default=900)
    parser.add_argument("--sample-interval-s", type=float, default=1)
    parser.add_argument("--speed-min-mps", type=float, default=0.5)
    parser.add_argument("--speed-max-mps", type=float, default=2)
    parser.add_argument("--radius-m", type=float, default=30)
    parser.add_argument("--area-width-m", type=float, default=200)
    parser.add_argument("--area-height-m", type=float, default=160)
    args = parser.parse_args(argv)
    if min(args.duration_s, args.sample_interval_s, args.speed_min_mps, args.radius_m,
           args.area_width_m, args.area_height_m) <= 0 or args.speed_max_mps < args.speed_min_mps:
        parser.error("durations, dimensions, and speeds must be positive; maximum speed must exceed minimum")
    args.output_root.mkdir(parents=True, exist_ok=False)
    for seed in args.seeds:
        run_seed(args, seed, args.output_root)


if __name__ == "__main__":
    main()
