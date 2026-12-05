"""Reproducible, sequential Epidemic baseline campaign and artifact-only report."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
from typing import Any

from meshpay.paths import ROOT
from meshpay.experiments.benchmark.run_artifacts import failure_reason, reserve_run

SPEC = ROOT / "configs/experiments/phase0_epidemic.json"
RATES = (0.1, 0.5, 1.0, 2.0, 4.0)
SEEDS = (20, 21, 22, 23, 24)
TOPOLOGIES = ("static", "mobile")
ENV = {
    "MESHPAY_DTN_CONTINUOUS_CONTACT": "0",
    "MESHPAY_DTN_LEGACY_VACCINE_PRUNING": "0",
    "MESHPAY_DTN_INCREMENTAL_INVENTORY": "0",
    "MESHPAY_DTN_FAIR_SWEEP": "0",
    "MESHPAY_ROUTER_TRACE_GZIP": "1",
    "MESHPAY_DTN_EVENT_LOG": "0",
}
REQUIRED = ("benchmark.json", "benchmark_config.json", "payment.log",
            "network_raw.jsonl", "radio_provenance.json", "wmediumd_stats.json",
            "radio_v2.jsonl.gz", "instrumentation_config.json")


def missing_artifacts(run_dir: Path) -> list[str]:
    missing = [name for name in REQUIRED if not (run_dir / name).is_file()]
    if not any((run_dir / "traces").glob("router-*.jsonl*")):
        missing.append("traces/router-*.jsonl*")
    return missing
TCP_SYSCTLS = ("net.ipv4.tcp_congestion_control", "net.ipv4.tcp_rmem",
               "net.ipv4.tcp_wmem", "net.ipv4.tcp_syn_retries",
               "net.ipv4.tcp_syncookies", "net.core.somaxconn",
               "net.ipv4.ip_local_port_range")


def kernel_tcp_settings() -> dict[str, str | None]:
    settings = {}
    for key in TCP_SYSCTLS:
        try:
            settings[key] = (Path("/proc/sys") / key.replace(".", "/")).read_text().strip()
        except OSError:
            settings[key] = None
    return settings


def load_spec(path: Path = SPEC) -> dict:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    expected = {
        "routing": "epidemic", "medium": "adhoc", "clients": 16, "authorities": 8,
        "wifi_mode": "ax5", "channel": 36, "radio_model_version": 2,
        "bw_mhz": 20, "mcs": 7, "radio_aggregate_limit": 16,
        "node_range_m": 30, "propagation_exp": 3.2,
        "area_width_m": 200, "area_height_m": 160,
        "min_velocity_mps": 0.5, "max_velocity_mps": 2.0,
        "mobile_model": "RandomDirection", "static_topology": "compact_grid_24",
        "weight_epoch_size": 10000, "payment_generation_s": 120,
        "settlement_s": 60, "max_bundles_per_exchange": 32,
        "max_bytes_per_exchange": 262144, "max_store_bundles": 0,
        "max_store_bytes": 0, "rates_tps": list(RATES), "seeds": list(SEEDS),
        "continuous_contact": False, "legacy_vaccine_pruning": False,
        "incremental_inventory": False, "fair_sweep": False,
        "trace": True, "keep_debug_logs": True,
    }
    for key, value in expected.items():
        if spec.get(key) != value:
            raise ValueError(f"baseline config {key} must be {value!r}")
    return spec


def rate_id(rate: float) -> str:
    if rate not in RATES:
        raise ValueError(f"rate {rate} is outside the baseline campaign")
    return f"rate{rate:g}".replace(".", "p")


def run_id(topology: str, rate: float, seed: int) -> str:
    if topology not in TOPOLOGIES or seed not in SEEDS:
        raise ValueError("topology or seed outside the baseline campaign")
    return f"{topology}_{rate_id(rate)}_seed{seed}"


def benchmark_command(spec: dict, run_dir: Path, topology: str, rate: float, seed: int) -> list[str]:
    if topology not in TOPOLOGIES or rate not in RATES or seed not in SEEDS:
        raise ValueError("requested run is outside the baseline campaign")
    args = [sys.executable, str(ROOT / "examples/meshpay_benchmark.py"),
            "--routing", "epidemic", "--medium", "adhoc", "--attack", "none",
            "--clients", "16", "--authorities", "8", "--wifi-mode", "ax5",
            "--channel", "36", "--radio-model-version", "2", "--bw-mhz", "20",
            "--radio-aggregate-limit", "16", "--node-range", "30",
            "--propagation-exp", "3.2", "--area-width", "200", "--area-height", "160",
            "--min-velocity", "0.5", "--max-velocity", "2",
            "--payment-rate", f"{rate:g}", "--duration", "120", "--settle-time", "60",
            "--warmup", str(spec["warmup_s"]), "--seed", str(seed),
            "--weight-epoch-size", "10000",
            "--max-voting-power-share", str(spec["max_voting_power_share"]),
            "--max-bundles-per-exchange", "32", "--max-bytes-per-exchange", "262144",
            "--max-store-bundles", "0", "--max-store-bytes", "0",
            "--no-continuous-contact", "--no-legacy-vaccine-pruning",
            "--trace", "--keep-debug-logs", "--no-clean", "--log-dir", str(run_dir)]
    if topology == "static":
        args += ["--no-mobility", "--static-topology", "compact_grid_24"]
    else:
        args += ["--mobility-profile", "uniform", "--static-topology", "line"]
    return args


def resolved_config(command: list[str]) -> dict:
    from meshpay.experiments.benchmark import runner
    original = sys.argv
    try:
        sys.argv = command[1:]
        return runner.build_config(runner.parse_args()).to_dict()
    finally:
        sys.argv = original


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _iter_jsonl(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _iter_event_lines(path: Path):
    """Read compact trace event names without decoding unrelated bundle records."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            marker = '"event":"'
            start = line.find(marker)
            if start < 0:
                # Older whitespace-formatted traces are still supported.
                if line.strip():
                    yield json.loads(line).get("event"), line
                continue
            start += len(marker)
            end = line.find('"', start)
            if end >= 0:
                yield line[start:end], line


def summarize_run(run_dir: Path, topology: str, rate: float, seed: int) -> dict[str, Any]:
    status = _read_json(run_dir / "phase0_status.json") or {}
    benchmark = _read_json(run_dir / "benchmark.json")
    config = _read_json(run_dir / "benchmark_config.json")
    row: dict[str, Any] = {
        "run_id": run_id(topology, rate, seed), "topology": topology,
        "offered_tps": rate, "seed": seed,
        "status": status.get("status", "INCOMPLETE" if (run_dir / "manifest.json").exists() else "NOT_STARTED"),
        "exit_code": status.get("exit_code"),
        "missing_artifacts": missing_artifacts(run_dir),
        "measurement_availability": {
            "radio_mac": (run_dir / "wmediumd_stats.json").is_file(),
            "discovery_and_dtn_events": bool(list((run_dir / "traces").glob("router-*.jsonl*"))),
            "tcp_info": False, "tcp_receive_window": False,
            "arp_timing": False, "effective_tx_power_per_station": False,
            "packet_capture": False, "nominal_contact_trace": False,
        },
    }
    if benchmark is None or config is None:
        row["complete"] = False
        row["workload_valid"] = False
        row["latency_accounting_valid"] = False
        row["analysis_eligible"] = False
        row["transport_positive"] = False
        return row
    expected = {"routing": "epidemic", "medium": "adhoc", "clients": 16,
                "authorities": 8, "radio_model_version": 2, "bw_mhz": 20,
                "node_range": 30, "payment_rate": rate, "seed": seed,
                "duration": 120, "settle_time": 60, "warmup": 5,
                "area_width": 200, "area_height": 160,
                "min_velocity": .5, "max_velocity": 2,
                "weight_epoch_size": 10000,
                "max_bundles_per_exchange": 32, "max_bytes_per_exchange": 262144,
                "continuous_contact": False,
                "legacy_vaccine_pruning": False,
                "no_mobility": topology == "static",
                "static_topology": "compact_grid_24" if topology == "static" else "line"}
    mismatches = {key: {"expected": value, "actual": config.get(key)}
                  for key, value in expected.items() if config.get(key) != value}
    row["config_mismatches"] = mismatches
    payment = benchmark.get("payment_metrics", {})
    summary = payment.get("summary", {})
    latency = payment.get("latency_ms", {}).get("time_to_quorum", {})
    km = payment.get("kaplan_meier_time_to_quorum", {})
    network = benchmark.get("network_metrics", {}).get("summary", {})
    radio = _read_json(run_dir / "wmediumd_stats.json") or {}
    for key, value in (("mcs", 7), ("bw_mhz", 20)):
        if radio.get(key) != value:
            mismatches[f"effective_radio_{key}"] = {"expected": value, "actual": radio.get(key)}
    quorum = benchmark.get("weighted_quorum", {})
    fixed_weights = {f"auth{i}": 125000 for i in range(1, 9)}
    if quorum.get("epoch") != 0 or quorum.get("weights") != fixed_weights:
        mismatches["fixed_voting_weights"] = {"expected_epoch": 0,
                                               "expected_weights": fixed_weights,
                                               "actual_epoch": quorum.get("epoch"),
                                               "actual_weights": quorum.get("weights")}
    funnel = Counter()
    authority_orders = set()
    authority_nodes = {f"auth{i}" for i in range(1, int(config.get("authorities", 0)) + 1)}
    if (run_dir / "payment.log").is_file():
        for event in _iter_jsonl(run_dir / "payment.log"):
            name = event.get("event")
            funnel[name] += 1
            if (name == "payment_payload_delivered"
                    and event.get("payload_type") == "transfer_order"
                    and event.get("node") in authority_nodes):
                authority_orders.add(event.get("order_id"))
    transport = Counter()
    failure_phases = Counter()
    watched = {"beacon_received", "unicast_probe_sent", "peer_reply_received",
               "exchange", "contact_missed", "exchange_failed",
               "exchange_deferred", "incoming_exchange_deferred", "incoming_exchange"}
    for path in sorted((run_dir / "traces").glob("router-*.jsonl*")):
        for name, line in _iter_event_lines(path):
            if name in watched:
                transport[name] += 1
            if name in {"contact_missed", "exchange_failed"}:
                event = json.loads(line)
                failure_phases[f"{name}:{event.get('phase', 'unknown')}"] += 1
    fresh_connect_ms = []
    tcp_sessions = 0
    for path in sorted((run_dir / "radio_sidecars").glob("*.jsonl.gz")):
        for name, line in _iter_event_lines(path):
            if name == "session_open" and json.loads(line).get("initiator"):
                tcp_sessions += 1
            elif name == "connect_timing":
                event = json.loads(line)
                fresh_connect_ms.append((event["end_ns"]-event["begin_ns"]) / 1e6)
    fresh_connect_ms.sort()
    created = summary.get("payments_created")
    confirmed = summary.get("payments_confirmed")
    traffic_duration = benchmark.get("timing", {}).get("traffic_duration_s")
    expected_created = math.ceil(rate * 120)
    workload_valid = (isinstance(traffic_duration, (int, float))
                      and abs(traffic_duration - 120) <= 1.2
                      and created == expected_created
                      and summary.get("payments_failed_to_submit") == 0
                      and summary.get("payments_skipped") == 0)
    latency_accounting_valid = (km.get("observations") == created
                                and km.get("events") == confirmed
                                and km.get("censored") == created - confirmed
                                if isinstance(created, int) and isinstance(confirmed, int) else False)
    complete = not row["missing_artifacts"] and not mismatches and status.get("status") == "COMPLETED"
    row.update({
        "complete": complete,
        "workload_valid": workload_valid,
        "latency_accounting_valid": latency_accounting_valid,
        "analysis_eligible": complete and workload_valid and latency_accounting_valid,
        "traffic_duration_s": traffic_duration,
        "expected_payments_created": expected_created,
        "payments_created": created, "payments_confirmed": confirmed,
        "payments_accepted": summary.get("payments_accepted"),
        "confirmation_rate": confirmed / created if created else None,
        "acceptance_rate": summary.get("payments_accepted", 0) / created if created else None,
        "authority_delivered_order_count": len(authority_orders),
        "transport_positive": bool(authority_orders and confirmed),
        "mean_quorum_latency_ms_confirmed_only": latency.get("avg"),
        "quorum_latency_p50_ms_confirmed_only": latency.get("p50"),
        "quorum_latency_p95_ms_confirmed_only": latency.get("p95"),
        "quorum_censored": km.get("censored"),
        "quorum_events": km.get("events"), "quorum_observations": km.get("observations"),
        "quorum_curve": km.get("curve", []),
        "observation_end_time": benchmark.get("timing", {}).get("ended_at"),
        "interface_tx_bytes_per_second": network.get("tx_bytes_per_second"),
        "interface_rx_bytes_per_second": network.get("rx_bytes_per_second"),
        "payment_payload_tx_bytes_per_second": summary.get("tx_bytes_per_second"),
        "radio_unicast_data_queued": radio.get("unicast_data_queued"),
        "radio_unicast_data_acked": radio.get("unicast_data_acked"),
        "radio_unicast_data_dropped_noack": radio.get("unicast_data_dropped_noack"),
        "radio_unicast_tx_retries_extra": radio.get("unicast_tx_retries_extra"),
        "radio_effective_mcs": radio.get("mcs"),
        "radio_effective_bw_mhz": radio.get("bw_mhz"),
        "fresh_tcp_connect_count": len(fresh_connect_ms),
        "fresh_tcp_connect_median_ms": statistics.median(fresh_connect_ms) if fresh_connect_ms else None,
        "fresh_tcp_connect_p95_ms": fresh_connect_ms[int(.95*(len(fresh_connect_ms)-1))] if fresh_connect_ms else None,
        "outbound_tcp_session_open_count": tcp_sessions,
        "quorum_epoch": benchmark.get("weighted_quorum", {}).get("epoch"),
        "quorum_weights": benchmark.get("weighted_quorum", {}).get("weights"),
        "payment_funnel_events": dict(funnel), "transport_events": dict(transport),
        "transport_failures_by_phase": dict(failure_phases),
    })
    return row


def write_report(output_root: Path, spec: dict, config_path: Path = SPEC,
                 report_dir: Path | None = None) -> list[dict]:
    report_dir = report_dir or output_root
    report_dir.mkdir(parents=True, exist_ok=True)
    rows = [summarize_run(output_root / run_id(t, r, s), t, r, s)
            for t in TOPOLOGIES for r in RATES for s in SEEDS]
    (report_dir / "phase0_report.json").write_text(json.dumps({
        "schema_version": 1, "baseline_id": spec["baseline_id"],
        "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "expected_run_count": len(rows), "completed_run_count": sum(x["complete"] for x in rows),
        "analysis_eligible_run_count": sum(x.get("analysis_eligible", False) for x in rows),
        "transport_positive_run_count": sum(x.get("transport_positive", False) for x in rows),
        "runs": rows,
        "note": "Missing, failed and workload-invalid runs remain visible; scientific rates use only analysis-eligible runs.",
    }, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    scalar = [{key: value for key, value in row.items() if not isinstance(value, (dict, list))}
              for row in rows]
    with (report_dir / "phase0_runs.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted({key for row in scalar for key in row}))
        writer.writeheader()
        writer.writerows(scalar)
    groups = []
    for topology in TOPOLOGIES:
        for rate in RATES:
            sample = [row for row in rows if row["topology"] == topology
                      and row["offered_tps"] == rate]
            valid = [row for row in sample if row.get("analysis_eligible")]
            rates = [row["confirmation_rate"] for row in valid if row["confirmation_rate"] is not None]
            groups.append({"topology": topology, "offered_tps": rate,
                           "planned_seeds": len(sample),
                           "artifact_complete_seeds": sum(row.get("complete", False) for row in sample),
                           "analysis_eligible_seeds": len(valid),
                           "transport_positive_seeds": sum(row.get("transport_positive", False) for row in valid),
                           "confirmation_rate_mean": statistics.mean(rates) if rates else None,
                           "confirmation_rate_min": min(rates) if rates else None,
                           "confirmation_rate_max": max(rates) if rates else None})
    (report_dir / "phase0_groups.json").write_text(json.dumps(groups, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (report_dir / "phase0_groups.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(groups[0]))
        writer.writeheader(); writer.writerows(groups)
    write_figures(report_dir, rows)
    return rows


def write_figures(output_root: Path, rows: list[dict]) -> None:
    complete = [row for row in rows if row.get("analysis_eligible")]
    if not complete:
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False,
                         "axes.spines.right": False, "savefig.dpi": 300})
    colors = {"static": "#1666a3", "mobile": "#c04b32"}
    fig, ax = plt.subplots(figsize=(6.3, 3.8), layout="constrained")
    for topology in TOPOLOGIES:
        xs, means, lo, hi = [], [], [], []
        for rate in RATES:
            values = [row["confirmation_rate"] for row in complete
                      if row["topology"] == topology and row["offered_tps"] == rate]
            if values:
                xs.append(rate); means.append(float(np.mean(values)))
                lo.append(float(np.min(values))); hi.append(float(np.max(values)))
        if xs:
            ax.errorbar(xs, means, yerr=[np.array(means)-lo, np.array(hi)-means],
                        marker="o", capsize=3, color=colors[topology], label=topology)
    ax.set(xlabel="Offered payments per second", ylabel="Confirmed / created", ylim=(0, 1.02))
    ax.set_xscale("symlog", linthresh=0.1)
    ax.set_xticks(RATES, [f"{rate:g}" for rate in RATES])
    ax.legend(frameon=False)
    for suffix in ("png", "pdf"):
        fig.savefig(output_root / f"phase0_confirmation_rate.{suffix}")
    plt.close(fig)
    seed20 = [row for row in complete if row["seed"] == 20 and row["quorum_curve"]]
    if not seed20:
        return
    fig, axes = plt.subplots(1, 5, figsize=(12.5, 2.8), sharey=True, layout="constrained")
    for ax, rate in zip(axes, RATES):
        for topology in TOPOLOGIES:
            row = next((row for row in complete if row["topology"] == topology
                        and row["offered_tps"] == rate and row["seed"] == 20), None)
            if row and row["quorum_curve"]:
                curve = row["quorum_curve"]
                ax.step([p["time_s"] for p in curve],
                        [1-p["survival_probability"] for p in curve], where="post",
                        label=f"{topology} (n={row['quorum_observations']}, censored={row['quorum_censored']})",
                        color=colors[topology])
        ax.set_title(f"{rate:g} TPS")
        ax.set_xlabel("Seconds since creation")
        ax.grid(alpha=0.2)
    axes[0].set_ylabel("Estimated P(quorum by time)")
    axes[-1].legend(frameon=False, fontsize=7, loc="lower right")
    for suffix in ("png", "pdf"):
        fig.savefig(output_root / f"phase0_seed20_quorum_cdf.{suffix}")
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run", "report"))
    parser.add_argument("--config", type=Path, default=SPEC)
    parser.add_argument("--output-root", type=Path, default=ROOT / "results/phase0_epidemic")
    parser.add_argument("--report-dir", type=Path,
                        help="Write reports here while reading immutable runs from --output-root.")
    parser.add_argument("--topologies", nargs="+", choices=TOPOLOGIES, default=list(TOPOLOGIES))
    parser.add_argument("--rates", nargs="+", type=float, default=list(RATES))
    parser.add_argument("--seeds", nargs="+", type=int, default=list(SEEDS))
    parser.add_argument("--resume", action="store_true", help="Skip already reserved runs and keep their recorded status.")
    args = parser.parse_args(argv)
    spec = load_spec(args.config)
    root = args.output_root.resolve()
    if args.action == "report":
        destination = args.report_dir.resolve() if args.report_dir else root
        rows = write_report(root, spec, args.config, destination)
        print(f"Report: {destination / 'phase0_report.json'}; complete {sum(row['complete'] for row in rows)}/{len(rows)}")
        return
    if args.report_dir is not None:
        parser.error("--report-dir is only valid for the report action")
    requested = [(t, r, s) for t in args.topologies for r in args.rates for s in args.seeds]
    for t, r, s in requested:
        run_id(t, r, s)
    if args.action == "run":
        if os.geteuid() != 0:
            raise SystemExit("Mininet-WiFi campaign requires root; use sudo env WMEDIUMD_DIR=... python3 -m ... run")
        if not os.environ.get("WMEDIUMD_DIR"):
            raise SystemExit("set WMEDIUMD_DIR to the native wmediumd source checkout")
        dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
        if dirty:
            raise SystemExit("commit or isolate workspace changes before a provenance run")
    for topology, rate, seed in requested:
        run_dir = root / run_id(topology, rate, seed)
        command = benchmark_command(spec, run_dir, topology, rate, seed)
        if args.action == "plan":
            print(" ".join(command))
            continue
        if run_dir.exists():
            if args.resume:
                print(f"{run_dir.name}: existing run retained", flush=True)
                continue
            raise SystemExit(f"run already exists: {run_dir}; use --resume or a new output root")
        config = resolved_config(command)
        env = os.environ.copy()
        env.update(ENV)
        reserve_run(run_dir, config, root=ROOT, baseline_id=spec["baseline_id"],
                    command=command, purpose="epidemic_phase0_baseline",
                    instrumentation={"trace": True, "radio_trace": True,
                                     "baseline_spec_sha256": hashlib.sha256(args.config.read_bytes()).hexdigest(),
                                     "effective_relevant_environment": {
                                         key: value for key, value in sorted(env.items())
                                         if key.startswith(("WMEDIUMD_", "MESHPAY_DTN_",
                                                            "MESHPAY_RADIO_", "MESHPAY_ROUTER_"))},
                                     "wmediumd_dir": env["WMEDIUMD_DIR"],
                                     "tcp_settings": {"congestion_control": "kernel_default",
                                                      "nagle": "TCP_NODELAY in router",
                                                      "listen_backlog": 256,
                                                      "sysctls": kernel_tcp_settings(),
                                                      "timeouts": "see resolved_legacy_transport"}})
        with (run_dir / "console.log").open("w", encoding="utf-8") as stream:
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, check=False)
        missing = missing_artifacts(run_dir)
        status = {"schema_version": 1, "exit_code": result.returncode,
                  "missing_artifacts": missing,
                  "failure_reason": failure_reason(result.returncode, None, run_dir / "console.log"),
                  "status": "COMPLETED" if result.returncode == 0 and not missing else "FAILED"}
        (run_dir / "phase0_status.json").write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
        print(f"{run_dir.name}: {status['status']}", flush=True)
        if status["status"] != "COMPLETED":
            print("Stopping campaign after failed run; use --resume after diagnosis.", flush=True)
            break
    write_report(root, spec, args.config)


if __name__ == "__main__":
    main()
