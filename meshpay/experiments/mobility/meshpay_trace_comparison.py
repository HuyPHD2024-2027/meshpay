"""Compare the displayed pairwise encounter formula with actual MeshPay traces."""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from pathlib import Path

from .encounter_analysis import finite_rectangle_rate, km_cdf, pair_records, write_csv


def load_run(run_dir):
    config = json.loads((run_dir / "benchmark_config.json").read_text())
    raw = [json.loads(line) for line in (run_dir / "phase1_positions.jsonl").open()]
    if len(raw) < 3 or config["no_mobility"]:
        raise ValueError(f"missing mobile position trace: {run_dir}")
    names = list(raw[0]["positions"])
    if len(names) != config["clients"] + config["authorities"]:
        raise ValueError(f"node count disagrees with configuration: {run_dir}")
    start_ns = raw[0]["monotonic_ns"]
    samples = []
    for row in raw:
        if set(row["positions"]) != set(names) or row.get("missing"):
            raise ValueError(f"missing node positions: {run_dir}")
        samples.append({"elapsed_s": (row["monotonic_ns"] - start_ns) / 1e9,
                        "positions": {name: row["positions"][name][:2] for name in names}})
    return config, raw, samples, names


def relative_displacement_speed(raw, names):
    total = 0.0
    count = 0
    for previous, current in zip(raw, raw[1:]):
        dt = (current["monotonic_ns"] - previous["monotonic_ns"]) / 1e9
        if not 0 < dt < 1.5:
            raise ValueError("position sampling gap exceeds 1.5 seconds")
        velocities = {name: tuple((current["positions"][name][axis]
                                   - previous["positions"][name][axis]) / dt
                                  for axis in (0, 1)) for name in names}
        for left, right in itertools.combinations(names, 2):
            total += math.dist(velocities[left], velocities[right])
            count += 1
    return total, count


def analyze(run_roots, output, deadlines=(30, 60, 120, 180)):
    if isinstance(run_roots, Path):
        run_roots = [run_roots]
    run_dirs = sorted(p for root in run_roots for p in root.glob("mobile2*")
                      if (p / "phase1_positions.jsonl").exists())
    if not run_dirs:
        raise ValueError(f"no mobile2 position traces in {run_roots}")
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    records_by_seed = {}
    all_records = []
    speed_total = speed_count = 0
    signature = None
    for run_dir in run_dirs:
        config, raw, samples, names = load_run(run_dir)
        current_signature = tuple(config[key] for key in (
            "clients", "authorities", "area_width", "area_height", "node_range",
            "min_velocity", "max_velocity", "mobility_profile", "no_mobility",
            "payment_rate", "routing", "medium", "wifi_mode", "duration", "settle_time"))
        if signature is None:
            signature = current_signature
            reference = config
        elif current_signature != signature:
            raise ValueError(f"mobility configurations differ: {run_dir}")
        seed = config["seed"]
        if seed in records_by_seed:
            raise ValueError(f"duplicate seed: {seed}")
        records = pair_records(samples, names, config["node_range"], 1)
        if len(records) != math.comb(len(names), 2):
            raise ValueError(f"pair count mismatch: {run_dir}")
        for record in records:
            record["seed"] = seed
        records_by_seed[seed] = records
        all_records.extend(records)
        s, n = relative_displacement_speed(raw, names)
        speed_total += s
        speed_count += n
        area = config["area_width"] * config["area_height"]
        formula_rate = 2 * config["node_range"] * (s/n) / area
        rectangle_rate, _, _ = finite_rectangle_rate(
            config["area_width"], config["area_height"], config["node_range"], s/n)
        events = sum(r["crossings"] for r in records)
        exposure = sum(r["outside_exposure_s"] for r in records)
        cdf_180 = km_cdf(records, [180])[0]["empirical_cdf"]
        rows.append(dict(seed=seed, pairs=len(records), samples=len(samples),
                         horizon_s=round(samples[-1]["elapsed_s"], 3),
                         crossings=events, outside_pair_s=exposure,
                         formula_rate_s=formula_rate, rectangle_rate_s=rectangle_rate,
                         emulation_rate_s=events/exposure,
                         mean_relative_displacement_mps=s/n,
                         formula_180s_cdf=1-math.exp(-formula_rate*180),
                         rectangle_180s_cdf=1-math.exp(-rectangle_rate*180),
                         emulation_180s_cdf=cdf_180,
                         initially_inside=sum(r["initial_inside"] for r in records),
                         right_censored_first_waits=sum(r["first_wait_censored"] and
                                                        not r["initial_inside"] for r in records)))
    rows.sort(key=lambda row: row["seed"])
    radius = reference["node_range"]
    area = reference["area_width"] * reference["area_height"]
    relative_speed = speed_total / speed_count
    formula_rate = 2 * radius * relative_speed / area
    rectangle_rate, inside_probability, flux_factor = finite_rectangle_rate(
        reference["area_width"], reference["area_height"], radius, relative_speed)
    events = sum(row["crossings"] for row in rows)
    exposure = sum(row["outside_pair_s"] for row in rows)
    pooled = dict(seed="pooled", pairs=len(all_records), samples=sum(row["samples"] for row in rows),
                  horizon_s=round(sum(row["horizon_s"] for row in rows), 3),
                  crossings=events, outside_pair_s=exposure,
                  formula_rate_s=formula_rate, rectangle_rate_s=rectangle_rate,
                  emulation_rate_s=events/exposure,
                  mean_relative_displacement_mps=relative_speed,
                  formula_180s_cdf=1-math.exp(-formula_rate*180),
                  rectangle_180s_cdf=1-math.exp(-rectangle_rate*180),
                  emulation_180s_cdf=km_cdf(all_records, [180])[0]["empirical_cdf"],
                  initially_inside=sum(row["initially_inside"] for row in rows),
                  right_censored_first_waits=sum(row["right_censored_first_waits"] for row in rows))
    rows.append(pooled)
    cdf_rows = []
    for seed, records in sorted(records_by_seed.items()) + [("pooled", all_records)]:
        seed_row = next(row for row in rows if row["seed"] == seed)
        for record in km_cdf(records, deadlines):
            record.update(
                seed=seed,
                formula_cdf=1-math.exp(-seed_row["formula_rate_s"]*record["deadline_s"]),
                rectangle_cdf=1-math.exp(-seed_row["rectangle_rate_s"]*record["deadline_s"]))
            cdf_rows.append(record)
    write_csv(output / "rates.csv", rows)
    write_csv(output / "deadline_cdf.csv", cdf_rows)
    table_lines = [
        r"\begin{tabular}{@{}lrrr@{}}",
        r"\toprule",
        r"Seed & Adjusted formula & Emulation & Difference \\",
        r"\midrule",
    ]
    for row in rows:
        predicted, measured = row["rectangle_rate_s"], row["emulation_rate_s"]
        table_lines.append(f"{row['seed']} & {predicted*1e4:.2f} & {measured*1e4:.2f} & "
                           f"{(measured/predicted-1)*100:+.1f}\\% " + r"\\")
    table_lines.extend([r"\bottomrule", r"\end{tabular}"])
    (output / "per_run_table.tex").write_text("\n".join(table_lines) + "\n")
    (output / "comparison.json").write_text(json.dumps({
        "run_roots": [str(root) for root in run_roots],
        "run_directories": [str(p) for p in run_dirs],
        "nodes": reference["clients"] + reference["authorities"],
        "payment_rate_tps": reference["payment_rate"],
        "routing": reference["routing"], "medium": reference["medium"],
        "wifi_mode": reference["wifi_mode"],
        "configured_velocity_range": [reference["min_velocity"], reference["max_velocity"]],
        "area_m2": area, "radius_m": radius,
        "formula": "lambda = 2 r E[V_relative] / A; F(t) = 1 - exp(-lambda t)",
        "rectangle_adjustment": "lambda_rectangle = lambda_formula * flux_factor / (1 - inside_probability); assumes independent uniform positions and isotropic relative direction",
        "rectangle_flux_factor": flux_factor,
        "rectangle_inside_probability": inside_probability,
        "rectangle_multiplier": flux_factor / (1 - inside_probability),
        "relative_speed_source": "mean pairwise relative velocity from one-second MeshPay position differences",
        "formula_rate_s": formula_rate, "rectangle_rate_s": rectangle_rate,
        "emulation_rate_s": pooled["emulation_rate_s"],
        "formula_180s_cdf": 1-math.exp(-formula_rate*180),
        "rectangle_180s_cdf": 1-math.exp(-rectangle_rate*180),
        "emulation_180s_cdf": next(row["empirical_cdf"] for row in cdf_rows
                                    if row["seed"] == "pooled" and row["deadline_s"] == 180),
        "scope": "nominal geometric encounters, not radio service or payment delivery",
    }, indent=2) + "\n")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pooled_cdf = [row for row in cdf_rows if row["seed"] == "pooled"]
    plt.figure(figsize=(6.3, 3.8))
    plt.plot([row["deadline_s"] for row in pooled_cdf],
             [row["empirical_cdf"] for row in pooled_cdf], "o",
             color="#17365d", markersize=6, label="MeshPay emulation: observed encounters")
    times = list(range(181))
    plt.plot(times, [1-math.exp(-rectangle_rate*t) for t in times],
             color="#b75b10", linewidth=2, label="Finite-rectangle formula")
    plt.xlabel("Deadline (s)")
    plt.ylabel("Fraction of initially apart pairs met")
    plt.ylim(bottom=0)
    plt.legend(fontsize=8, loc="upper left")
    plt.tight_layout()
    plt.savefig(output / "formula_vs_meshpay.pdf")
    plt.close()
    return pooled


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    print(json.dumps(analyze(args.run_root, args.output), indent=2))


if __name__ == "__main__":
    main()
