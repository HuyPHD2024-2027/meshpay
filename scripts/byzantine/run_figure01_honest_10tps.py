#!/usr/bin/env python3
"""Prepare/run five matched honest seeds at each Figure 1 packet-loss level.

Default: write a plan only. --execute requires root and resumes validated runs.
--plot-only validates completed artifacts and replaces only Figure 1.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'logs/byzantine_publication/figure01_honest/rate_10'
SOURCE = ROOT / 'logs/byzantine_publication/scenario_01/rate_8/a00/loss00'
FIELDS = '''routing medium clients authorities node_range amount initial_balance warmup
settle_time area_width area_height min_velocity max_velocity mobility_start
max_submit_workers network_sample_interval weight_epoch_size max_voting_power_share
attack_target_count target_composition target_role'''.split()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')


def plan():
    runs = []
    for seed in range(21, 26):
        base = json.loads((SOURCE / f'seed_{seed}/benchmark_config.json').read_text())
        actor_config = json.loads(Path(base['byzantine_config']).read_text())
        actor_path = OUTPUT / 'configs' / f'seed_{seed}.json'
        dump(actor_path, actor_config)
        for loss in (0, 25, 50, 75):
            cfg = {key: base[key] for key in FIELDS}
            cfg.update(payment_rate=10.0, duration=600.0, accounts_per_station=1000,
                       attack='packetloss', attack_loss_probability=loss / 100,
                       attack_tpre=240.0, attack_tatk=120.0, attack_tpost=240.0,
                       seed=seed, byzantine_config=str(actor_path))
            fingerprint = hashlib.sha256(json.dumps({'config': cfg, 'actors': actor_config}, sort_keys=True).encode()).hexdigest()
            run_dir = OUTPUT / f'loss{loss:02d}/seed_{seed}'
            cmd = ['/usr/bin/python3', str(ROOT / 'examples/meshpay_benchmark.py')]
            for key, value in cfg.items():
                if key in {'area_width', 'area_height', 'min_velocity', 'max_velocity', 'mobility_start'}:
                    continue  # Fixed internally by the benchmark; still fingerprinted and validated.
                cmd.extend(['--' + key.replace('_', '-'), str(value)])
            if base['no_mobility']:
                cmd.append('--no-mobility')
            cmd.extend(['--keep-debug-logs', '--log-dir', str(run_dir), '--run-fingerprint', fingerprint])
            runs.append(dict(seed=seed, loss_probability=loss / 100, config=cfg,
                             fingerprint=fingerprint, source_run_dir=str(run_dir), command=cmd))
    return runs


def validate(run):
    path = Path(run['source_run_dir'])
    cfg = json.loads((path / 'benchmark_config.json').read_text())
    if cfg.get('run_fingerprint') != run['fingerprint']:
        raise ValueError(f'Fingerprint mismatch: {path}')
    for key, value in run['config'].items():
        if cfg.get(key) != value:
            raise ValueError(f'Config mismatch for {key}: {path}')
    if cfg.get('no_mobility') is not True:
        raise ValueError(f'Mobility mismatch: {path}')
    for role in ('users', 'authorities'):
        if cfg['byzantine'][role]['count'] != 0:
            raise ValueError(f'Non-honest actors: {path}')
    for name in ('payment.log', 'network_raw.jsonl', 'byzantine_safety.json'):
        if not (path / name).is_file():
            raise ValueError(f'Missing {name}: {path}')
    bench = json.loads((path / 'benchmark.json').read_text())
    counts = bench['payment_metrics']['summary']
    if not counts['payments_created'] or not counts['payments_confirmed']:
        raise ValueError(f'No valid payment progress: {path}')
    if run['loss_probability'] > 0:
        attack = bench['attack']
        if not attack['packet_loss_installation']['install_success']:
            raise ValueError(f'Loss installation failed: {path}')
        if not attack['packet_loss_cleanup']['cleanup_success'] or attack['packet_loss_rules_remaining_after_cleanup'] != 0:
            raise ValueError(f'Loss cleanup failed: {path}')
        if attack['packet_loss_drop_counters']['totals']['drop_packets'] <= 0:
            raise ValueError(f'No observed loss: {path}')
    return dict(stage=1, byzantine_weight_fraction_initial=0.0,
                loss_probability=run['loss_probability'], seed=run['seed'],
                traffic_duration_s=cfg['duration'], offered_rate_tps=10.0,
                source_run_dir=str(path), run_fingerprint=run['fingerprint'], **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--plot-only', action='store_true')
    args = parser.parse_args()
    runs = plan()
    dump(OUTPUT / 'run_plan.json', runs)
    if not args.execute and not args.plot_only:
        print(f'Prepared {len(runs)} runs: {OUTPUT / "run_plan.json"}')
        print('Run with sudo /usr/bin/python3 scripts/byzantine/run_figure01_honest_10tps.py --execute')
        return
    if args.execute and os.geteuid() != 0:
        parser.error('--execute requires root for Mininet-WiFi')
    records = []
    for run in runs:
        path = Path(run['source_run_dir'])
        if args.execute and not (path / 'benchmark.json').exists():
            path.mkdir(parents=True, exist_ok=True)
            if any(path.iterdir()):
                raise RuntimeError(f'Incomplete run directory; inspect before retrying: {path}')
            print(f'Running seed {run["seed"]}, loss {run["loss_probability"]:.0%}', flush=True)
            with (path / 'launcher.log').open('w') as log:
                subprocess.run(run['command'], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        records.append(validate(run))
        dump(OUTPUT / 'validated_runs.json', records)
    # Do not invoke the suite's main(): it deletes and regenerates other figures.
    sys.path.insert(0, str(Path(__file__).parent))
    import plot_task06_publication as plotting
    plotting.paper_style()
    per_run = plotting.read_json(plotting.DEFAULT_INPUT / 'per_run.json')
    evidence = plotting.plot_throughput_vs_loss(per_run, plotting.DEFAULT_FIGURES,
                                                plotting.DEFAULT_RESULT, honest_baseline=records)
    evidence['story'] = 'Measured honest confirmation throughput at 10 TPS offered, across configured packet-loss levels.'
    evidence['claim_guard'] = ('Five seeds, 600 s generation plus 120 s drain. Confirmation totals include drain; '
                               'other series retain their original 8 TPS experiments and differing durations. '
                               'Missing targeted-load 50%/75% points are omitted; no monotonic response is imposed.')
    dump(OUTPUT / 'figure01_evidence.json', evidence)
    evidence_path = plotting.DEFAULT_RESULT / 'figure_evidence_map.json'
    if evidence_path.exists():
        entries = plotting.read_json(evidence_path)
        entries = [evidence if item['id'] == 'figure01' else item for item in entries]
        plotting.write_evidence_map(plotting.DEFAULT_RESULT, entries)
        plotting.write_claim_table(plotting.DEFAULT_RESULT, entries)
    print(f'Updated {plotting.DEFAULT_FIGURES / "figure01_throughput_vs_loss.png"}')


if __name__ == '__main__':
    main()
