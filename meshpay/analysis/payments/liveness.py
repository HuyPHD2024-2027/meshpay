from __future__ import annotations
from meshpay.paths import ROOT, FIGURES_ROOT
"""Reconcile focused-suite traces and render measured figures.

Run with python3 -m meshpay.analysis.payments.liveness after emulation.
"""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
from math import inf
from pathlib import Path
from statistics import mean

from meshpay.experiments.liveness.load import ROOT as STRESS_ROOT, directory, inventory, matrix


def observe(path):
    cfg = json.loads((path / "benchmark_config.json").read_text())
    trace = path / "traces/payments.jsonl"
    stream = trace.open() if trace.exists() else gzip.open(str(trace) + ".gz", "rt")
    orders, confirmations = {}, {}
    votes = {"signed": defaultdict(dict), "returned": defaultdict(dict)}
    seen = set()
    markers = {}
    last = 0
    kinds = {"authority_signed_transfer": "signed", "signed_transfer_order_delivered_to_collector": "returned"}
    with stream:
        for line in stream:
            e = json.loads(line)
            kind, t, oid = e["event"], e["time"], e.get("order_id")
            last = max(last, t)
            if kind in ("runtime_stopped", "attack_started", "attack_stopped", "traffic_window_configured"):
                markers[kind] = e.get("started_at", t) if kind == "traffic_window_configured" else t
            if kind == "payment_created":
                orders.setdefault(oid, e)
            elif kind == "confirmation_created" and e.get("matches_created_order") is True:
                confirmations[oid] = min(confirmations.get(oid, inf), t)
            elif kind in kinds:
                stage = kinds[kind]
                if "signature_valid" not in e or "authority_weight_units" not in e:
                    continue
                seen.add(stage)
                if e.get("signature_valid") is not True or e.get("matches_created_order") is not True:
                    continue
                if stage == "returned" and e.get("accepted_by_collector") is not True:
                    continue
                key = (e["epoch"], e["authority"])
                times = votes[stage][oid]
                times[key] = min(times.get(key, inf), t)
    end = markers.get("runtime_stopped", last)
    start = markers["traffic_window_configured"]
    relay = cfg["attack"] == "relay"
    window = (markers.get("attack_started"), markers.get("attack_stopped")) if relay else (
        start + cfg["attack_tpre"], start + cfg["attack_tpre"] + cfg["attack_tatk"])
    counts = dict(created=len(orders), certified=0, during=0, during_certified=0,
                  during_censored=0, signed=0, returned=0, censored=0)
    delays = []
    for oid, e in orders.items():
        t = e["time"]
        delta = confirmations.get(oid, inf) - t
        follow = end - t
        timely = 0 <= delta <= 60
        censored = follow < 60 and not timely
        counts["certified"] += timely
        counts["censored"] += censored
        if None not in window and window[0] <= t < window[1]:
            counts["during"] += 1
            counts["during_certified"] += timely
            counts["during_censored"] += censored
        delays.append((delta, follow))
        for stage in votes:
            if stage not in seen or "committee_descriptor" not in e:
                counts[stage] = None
            elif counts[stage] is not None:
                weights = e["committee_descriptor"]["weights"]
                weight = sum(weights[a] for (epoch, a), at in votes[stage][oid].items()
                             if epoch == e["epoch"] and a in weights and t <= at <= t + 60)
                counts[stage] += weight >= e["quorum_threshold_units"]
    metrics = json.loads((path / "btvn_metrics.json").read_text())
    if (counts["created"], counts["certified"]) != (metrics["n_created"], metrics["n_certified_60s"]):
        raise ValueError("creation or certification counts disagree with retained metrics")
    return dict(**counts, delays=delays, complete="runtime_stopped" in markers,
                window_start=window[0], window_end=window[1])


def save(path, rows):
    if not rows:
        path.unlink(missing_ok=True)
        return
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def analyze(root, out):
    rows = inventory(root)
    out.mkdir(parents=True, exist_ok=True)
    values, curves, configs, pairs = [], [], {}, []
    for row, (seed, spec) in zip(rows, matrix()):
        if row["status"] != "PASS":
            continue
        path = directory(root, seed, spec)
        try:
            cfg = json.loads((path / "benchmark_config.json").read_text())
            for key in ("clients", "authorities", "routing", "duration", "warmup", "settle_time",
                        "area_width", "area_height", "node_range", "mobility_profile", "min_velocity",
                        "max_velocity", "attack", "payment_rate", "max_bundles_per_exchange", "max_store_bundles"):
                if cfg[key] != getattr(spec, key):
                    raise ValueError(f"{key} differs from plan")
            for key, expected in dict(seed=seed, medium="adhoc", wifi_mode="ax5", channel=36, bw_mhz=20).items():
                if cfg[key] != expected:
                    raise ValueError(f"{key} differs from plan")
            o = observe(path)
            if not o["complete"] or not o["created"]:
                raise ValueError("missing terminal marker or creation cohort")
            delays = o.pop("delays")
            configs[path.name] = cfg
            metrics = json.loads((path / "btvn_metrics.json").read_text())
            verified = None
            if spec.attack == "relay":
                placement = json.loads((path / "relay_placement_btvn.json").read_text())
                metadata = json.loads((path / "attack_metadata.json").read_text())
                targets = set(placement["selected_targets"])
                verified = (len(targets) == 4 and targets == {r["name"] for r in metadata["target_records"]}
                            and placement["selection_mode"] == spec.relay_selection
                            and Path(placement["control_dir"]).name == f"{spec.control_case_id}_seed{seed}"
                            and metrics["suppressed_bundles"] > 0 and o["window_start"] is not None
                            and o["window_end"] is not None and abs(o["window_end"]-o["window_start"]-180) < 5)
                if spec.relay_selection == "top_centrality":
                    verified = verified and all(r["benign_transit_forwards"] > 0 for r in placement["ranking"][:4])
            values.append(dict(case=spec.case_id, setting=spec.description, seed=seed, rate=spec.payment_rate,
                               control=spec.control_case_id, verified=verified, **o,
                               achieved_tps=o["created"]/cfg["duration"], timely_tps=o["certified"]/cfg["duration"]))
            if spec.description == "medium" and spec.payment_rate in (1, 5):
                for second in range(121):
                    certified = sum(0 <= d <= second for d, _ in delays)
                    unknown = sum(d > second and f < second for d, f in delays)
                    curves.append(dict(seed=seed, rate=spec.payment_rate, second=second, created=len(delays),
                                       certified=certified, unknown=unknown, lower=certified/len(delays),
                                       upper=(certified+unknown)/len(delays)))
        except (ValueError, KeyError, OSError, TypeError) as err:
            row.update(status="UNVERIFIED", error=str(err))
    save(out / "inventory.csv", rows)
    (out / "effective_configurations.json").write_text(json.dumps(configs, indent=2))
    index = {(r["case"], r["seed"]): r for r in values}
    for r in values:
        if not r["control"]:
            continue
        ctrl = index.get((r["control"], r["seed"]))
        if ctrl and r["verified"] and min(ctrl["during"], r["during"]) and not (ctrl["during_censored"] or r["during_censored"]):
            base = ctrl["during_certified"]/ctrl["during"]
            pairs.append(dict(setting=r["setting"], rate=r["rate"], seed=r["seed"], created=r["during"],
                              certified=r["during_certified"], benign_created=ctrl["during"],
                              benign_certified=ctrl["during_certified"], benign_pct=100*base,
                              delta_pp=100*(r["during_certified"]/r["during"]-base),
                              followup_s=60))
    mobility = [r for r in values if r["setting"] in ("medium", "low", "high", "mixed")]
    capacity = [r for r in values if r["setting"] in ("medium", "store16", "exchange2", "tight")]
    save(out/"mobility.csv", mobility)
    save(out/"capacity.csv", capacity)
    save(out/"relay.csv", pairs)
    save(out/"time_to_quorum.csv", curves)
    for name, data in (("mobility", mobility), ("capacity", capacity), ("relay", pairs), ("time_to_quorum", curves)):
        if not data:
            (out / f"{name}.png").unlink(missing_ok=True)
    render(out, mobility, capacity, pairs, curves)
    statuses = Counter(row["status"] for row in rows)
    notes = ["# Stress campaign findings", "", ", ".join(f"{n} {status.lower()}" for status, n in statuses.items()) + "."]
    if not values:
        notes.append("No verified stress-run observations are available.")
    else:
        notes.append(f"{len(values)} verified run cohorts and {len(pairs)} verified intervention comparisons.")
        for setting in sorted({r["setting"] for r in mobility}):
            block = [r for r in mobility if r["setting"] == setting and not r["censored"]]
            for rate in sorted({r["rate"] for r in block}):
                group = [r for r in block if r["rate"] == rate]
                fractions = [r["certified"]/r["created"] for r in group]
                notes.append(f"{setting}, {rate}/s, {len(group)} seeds: observed 60 s fraction "
                             f"{min(fractions):.1%} to {max(fractions):.1%}.")
    (out / "findings.md").write_text("\n\n".join(notes) + "\n")
    return values


def render(out, mobility, capacity, pairs, curves):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def lines(ax, data, field, denominator=None):
        groups = defaultdict(list)
        for r in data:
            if r[field] is not None and not r.get("censored", 0):
                val = r[field]/r[denominator] if denominator else r[field]
                groups[r["rate"]].append(val)
        xs = sorted(groups)
        if xs:
            line, = ax.plot(xs, [mean(groups[x]) for x in xs], marker="o", label=field)
            for x in xs:
                ax.scatter([x]*len(groups[x]), groups[x], facecolors="none", edgecolors=line.get_color())
            return line

    def finish(fig, name):
        fig.tight_layout()
        fig.savefig(out/f"{name}.png", dpi=300, bbox_inches="tight")
        plt.close(fig)

    if mobility:
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.7))
        for ax, field, denom, label in zip(axes, ("certified","timely_tps"), ("created",None),
                                           ("Fraction certified by 60 s","Timely payments/s")):
            for setting in ("low","medium","high","mixed"):
                line = lines(ax, [r for r in mobility if r["setting"] == setting], field, denom)
                if line:
                    line.set_label(setting)
            ax.set(xlabel="Offered payments/s", ylabel=label)
            ax.legend()
        finish(fig, "mobility")
    if capacity:
        fig, axes = plt.subplots(2, 2, figsize=(8, 6), sharex=True, sharey=True)
        for ax, name, title in zip(axes.flat, ("medium","store16","exchange2","tight"),
                                   ("Unbounded / 64","16 / 64","Unbounded / 2","16 / 2")):
            for field in ("signed","returned","certified"):
                lines(ax, [r for r in capacity if r["setting"] == name], field, "created")
            ax.set(title=title, ylim=(-.03, 1.03))
        axes.flat[0].legend()
        fig.supxlabel("Offered payments/s")
        fig.supylabel("Fraction of created payments by 60 s")
        finish(fig, "capacity")
    if pairs:
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.7))
        for ax, field, label in zip(axes, ("delta_pp","benign_pct"), ("Paired change (pp)","Honest control (%)")):
            for setting in sorted({r["setting"] for r in pairs}):
                line = lines(ax, [r for r in pairs if r["setting"] == setting], field)
                line.set_label(setting)
            ax.axhline(0, color=".4", linewidth=.8)
            ax.set(xlabel="Offered payments/s", ylabel=label)
        axes[0].legend()
        finish(fig, "relay")
    if curves:
        fig, ax = plt.subplots(figsize=(6, 4))
        for rate, seed in sorted({(r["rate"],r["seed"]) for r in curves}):
            block = [r for r in curves if (r["rate"],r["seed"]) == (rate,seed)]
            xs = [r["second"] for r in block]
            lower = [r["lower"] for r in block]
            line, = ax.step(xs, lower, where="post", label=f"{rate}/s, seed {seed}")
            ax.fill_between(xs, lower, [r["upper"] for r in block], step="post", alpha=.12, color=line.get_color())
        for sec in (60,120):
            ax.axvline(sec, color=".5", linestyle=":")
        ax.set(xlabel="Seconds since creation", ylabel="Fraction certified", ylim=(0,1.02))
        ax.legend()
        finish(fig, "time_to_quorum")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=STRESS_ROOT)
    parser.add_argument("--out", type=Path, default=FIGURES_ROOT / "paper_2026")
    args = parser.parse_args()
    analyze(args.root, args.out)


if __name__ == "__main__":main()
