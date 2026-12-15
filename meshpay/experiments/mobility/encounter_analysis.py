"""Analyze nominal geometric pair encounters in mobility-only position traces."""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from pathlib import Path


def pair_records(samples, names, radius, sample_interval_s=None):
    """Return one record per unordered pair, retaining unavailable observation gaps."""
    records = []
    start_t = samples[0]["elapsed_s"]
    if sample_interval_s is not None:
        start_t = round(start_t / sample_interval_s) * sample_interval_s
    for left, right in itertools.combinations(names, 2):
        state = None
        first = None
        starts = []
        durations = []
        missing = 0
        outside_exposure = 0.0
        initial_inside = False
        first_observed = False
        boundary_censored = 0
        for sample in samples:
            a, b = sample["positions"].get(left), sample["positions"].get(right)
            t = sample["elapsed_s"]
            if sample_interval_s is not None:
                t = round(t / sample_interval_s) * sample_interval_s
            if a is None or b is None:
                missing += 1
                if state is True:
                    boundary_censored += 1
                state = None
                continue
            inside = math.dist(a, b) <= radius
            if not first_observed:
                initial_inside = inside
                first_observed = True
                if inside:
                    boundary_censored += 1
            if state is not None:
                dt = t - previous_t
                if dt > 0 and not state:
                    outside_exposure += dt
                if not state and inside:
                    starts.append(t)
                    if first is None:
                        first = t - start_t
                    contact_start = t
                elif state and not inside and contact_start is not None:
                    durations.append(t - contact_start)
                    contact_start = None
            elif inside:
                contact_start = None  # left boundary or observation gap
            state = inside
            previous_t = t
        if state is True:
            boundary_censored += 1
        horizon = samples[-1]["elapsed_s"] - samples[0]["elapsed_s"]
        if sample_interval_s is not None:
            horizon = round(horizon / sample_interval_s) * sample_interval_s
        records.append(dict(pair=f"{left}-{right}", initial_inside=initial_inside,
                            first_wait_s=first, first_wait_censored=first is None,
                            wait_horizon_s=horizon, missing_samples=missing,
                            crossings=len(starts), outside_exposure_s=outside_exposure,
                            complete_contact_durations=len(durations),
                            mean_complete_contact_duration_s=(sum(durations) / len(durations)
                                                              if durations else None),
                            boundary_censored_contacts=boundary_censored))
    return records


def km_cdf(records, deadlines):
    eligible = [r for r in records if not r["initial_inside"] and not r["missing_samples"]]
    observations = sorted((r["first_wait_s"] if r["first_wait_s"] is not None
                           else r["wait_horizon_s"], r["first_wait_s"] is not None)
                          for r in eligible)
    result = []
    for deadline in deadlines:
        at_risk = len(observations)
        survival = 1.0
        for t, group in itertools.groupby(observations, key=lambda item: item[0]):
            if t > deadline:
                break
            same_time = list(group)
            events = sum(is_event for _, is_event in same_time)
            if events and at_risk:
                survival *= 1 - events / at_risk
            at_risk -= len(same_time)
        result.append(dict(deadline_s=deadline, empirical_cdf=1 - survival,
                           eligible_pairs=len(eligible), remaining_at_risk=at_risk))
    return result


def relative_speed_mean(vmin, vmax, steps=320, time_weighted=False):
    # Midpoint quadrature over two independent speeds and relative angle.
    # Mininet-WiFi draws a uniform speed per independent flight distance. At a
    # random wall-clock instant, a flight is sampled in proportion to 1/speed.
    total = 0.0
    weight_total = 0.0
    for i in range(steps):
        v = vmin + (vmax - vmin) * (i + 0.5) / steps
        for j in range(steps):
            w = vmin + (vmax - vmin) * (j + 0.5) / steps
            # Angular integral is cheaper than a third midpoint dimension via elliptic E.
            angular = sum(math.sqrt(v*v + w*w - 2*v*w*math.cos(2*math.pi*(k+0.5)/64))
                          for k in range(64)) / 64
            weight = 1 / (v*w) if time_weighted else 1.0
            total += angular * weight
            weight_total += weight
    return total / weight_total


def finite_rectangle_rate(width, height, radius, mean_relative_speed):
    """Outside-conditioned inward flux for uniform positions in a rectangle.

    The relative-position density is (W-|x|)(H-|y|)/A^2. Integrating its
    inward flux around the radius-r circle gives the geometry factor below.
    The denominator matches the crossing/outside-exposure rate estimator.
    Requires r <= min(W, H) and isotropic velocity directions independent of
    position; it is still an approximation for the implemented mobility.
    """
    if not 0 < radius <= min(width, height):
        raise ValueError("radius must be positive and no larger than either area side")
    area = width * height
    inside_probability = (math.pi * area * radius**2
                          - 4 * (width + height) * radius**3 / 3
                          + radius**4 / 2) / area**2
    flux_geometry_factor = (1 - 2 * radius * (width + height) / (math.pi * area)
                            + radius**2 / (math.pi * area))
    rate = (2 * radius * mean_relative_speed / area
            * flux_geometry_factor / (1 - inside_probability))
    return rate, inside_probability, flux_geometry_factor


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def analyze(root, output=None, deadlines=(30, 60, 120, 300, 600, 900)):
    output = output or root / "analysis"
    output.mkdir(parents=True, exist_ok=True)
    all_records = []
    rate_rows = []
    for run_dir in sorted(root.glob("seed_*")):
        config = json.loads((run_dir / "config.json").read_text())
        status = json.loads((run_dir / "status.json").read_text())
        if not status["valid"]:
            raise ValueError(f"invalid run: {run_dir}")
        samples = [json.loads(line) for line in (run_dir / "positions.jsonl").read_text().splitlines()]
        names = config["nodes"]
        records = pair_records(samples, names, config["radius_m"], config["sample_interval_s"])
        if len(records) != 276:
            raise ValueError(f"expected 276 pairs: {run_dir}")
        for row in records:
            row["seed"] = config["seed"]
        all_records.extend(records)
        events = sum(r["crossings"] for r in records)
        exposure = sum(r["outside_exposure_s"] for r in records)
        rate_rows.append(dict(seed=config["seed"], pairs=len(records), crossings=events,
                              outside_exposure_s=exposure, rate_per_pair_s=events/exposure if exposure else None,
                              initial_inside_pairs=sum(r["initial_inside"] for r in records),
                              right_censored_first_waits=sum(r["first_wait_censored"] and not r["initial_inside"] for r in records),
                              pairs_with_missing_samples=sum(bool(r["missing_samples"]) for r in records),
                              boundary_censored_contacts=sum(r["boundary_censored_contacts"] for r in records)))
    if not rate_rows:
        raise ValueError(f"no seed runs in {root}")
    first = json.loads((next(root.glob("seed_*")) / "config.json").read_text())
    area = first["area_width_m"] * first["area_height_m"]
    radius = first["radius_m"]
    mean_speed = (first["speed_min_mps"] + first["speed_max_mps"]) / 2
    constant_rate = 8 * radius * mean_speed / (math.pi * area)
    variable_rate = 2 * radius * relative_speed_mean(first["speed_min_mps"], first["speed_max_mps"]) / area
    weighted_rate = 2 * radius * relative_speed_mean(first["speed_min_mps"], first["speed_max_mps"],
                                                     time_weighted=True) / area
    rectangle_rate, inside_probability, flux_factor = finite_rectangle_rate(
        first["area_width_m"], first["area_height_m"], radius,
        relative_speed_mean(first["speed_min_mps"], first["speed_max_mps"], time_weighted=True))
    events = sum(r["crossings"] for r in all_records)
    exposure = sum(r["outside_exposure_s"] for r in all_records)
    pooled = dict(seed="pooled", pairs=len(all_records), crossings=events,
                  outside_exposure_s=exposure, rate_per_pair_s=events/exposure if exposure else None,
                  initial_inside_pairs=sum(r["initial_inside"] for r in all_records),
                  right_censored_first_waits=sum(r["first_wait_censored"] and not r["initial_inside"] for r in all_records),
                  pairs_with_missing_samples=sum(bool(r["missing_samples"]) for r in all_records),
                  boundary_censored_contacts=sum(r["boundary_censored_contacts"] for r in all_records))
    rate_rows.append(pooled)
    cdf_rows = []
    for label, records in [(str(r["seed"]), [p for p in all_records if p["seed"] == r["seed"]]) for r in rate_rows[:-1]] + [("pooled", all_records)]:
        fitted_rate = next(r["rate_per_pair_s"] for r in rate_rows if str(r["seed"]) == label)
        for row in km_cdf(records, deadlines):
            row.update(seed=label, analytical_constant_cdf=1-math.exp(-constant_rate*row["deadline_s"]),
                       analytical_variable_cdf=1-math.exp(-variable_rate*row["deadline_s"]),
                       time_weighted_speed_cdf=1-math.exp(-weighted_rate*row["deadline_s"]),
                       finite_rectangle_cdf=1-math.exp(-rectangle_rate*row["deadline_s"]),
                       measured_rate_exponential_cdf=1-math.exp(-fitted_rate*row["deadline_s"]))
            cdf_rows.append(row)
    write_csv(output / "pair_records.csv", all_records)
    write_csv(output / "rate_table.csv", rate_rows)
    write_csv(output / "deadline_cdf.csv", cdf_rows)
    (output / "model.json").write_text(json.dumps({"area_m2": area, "radius_m": radius,
        "constant_mean_speed_rate_s": constant_rate, "variable_speed_rate_s": variable_rate,
        "time_weighted_speed_rate_s": weighted_rate,
        "finite_rectangle_rate_s": rectangle_rate,
        "finite_rectangle_inside_probability": inside_probability,
        "finite_rectangle_flux_factor": flux_factor,
        "measured_pooled_rate_s": pooled["rate_per_pair_s"],
        "method": "Groenevelt et al. Lemma 4, L^2 replaced by A; rectangular-area approximation",
        "speed_adjustment": "Mininet-WiFi samples uniform speed per independent flight distance; stationary time density is proportional to 1/v",
        "finite_rectangle_method": "inward flux through the radius circle using independent uniform positions in a W by H rectangle, divided by outside probability",
        "measured_rate_exponential": "descriptive fit using observed crossing rate, not an independent prediction"}, indent=2) + "\n")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pooled_cdf = [r for r in cdf_rows if r["seed"] == "pooled"]
    plt.figure(figsize=(6.3, 3.8))
    plt.plot([r["deadline_s"] for r in pooled_cdf], [r["empirical_cdf"] for r in pooled_cdf],
             "o", color="#17365d", markersize=6, label="Emulation: observed first encounters")
    times = list(range(901))
    plt.plot(times, [1-math.exp(-rectangle_rate*t) for t in times], "-",
             color="#d97706", linewidth=2, label="Formula: predicted first encounters")
    plt.xlabel("Deadline (s)")
    plt.ylabel("Fraction of pairs with first encounter")
    plt.ylim(0, 1)
    plt.legend(fontsize=8, loc="lower right")
    plt.tight_layout()
    plt.savefig(output / "encounter_cdf.pdf")
    # Keep the intermediate references available for technical diagnosis,
    # while the slide uses the simpler prediction-versus-observation figure.
    plt.plot(times, [1-math.exp(-pooled["rate_per_pair_s"]*t) for t in times], "--",
             color="#17365d", linewidth=1.4, label="Exponential fit at measured rate")
    plt.plot(times, [1-math.exp(-variable_rate*t) for t in times], ":",
             color="#9b1c31", linewidth=1.7, label="Original area approximation")
    plt.legend(fontsize=7.5, loc="lower right")
    plt.savefig(output / "encounter_cdf_diagnostic.pdf")
    plt.close()
    return pooled


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(analyze(args.input_root, args.output), indent=2))


if __name__ == "__main__":
    main()
