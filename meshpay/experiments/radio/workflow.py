"""The approved calibration -> 20-client base -> publication workflow."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from meshpay.paths import ROOT
from meshpay.experiments.common.checks import check

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',nargs='?',type=Path)
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    output=args.output or ROOT/'results/radio_exchange_v2/ax5-audit-r3'/('approved_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    if args.dry_run:
        import json
        print(json.dumps(dict(output=str(output),clients=20,authorities=8,seed=101,
            generation_seconds=540,settlement_seconds=60,stages=['checks','install','calibration','mobile','figures','slides']),indent=2))
        return
    if not args.check_only and os.geteuid()!=0:parser.error('Mininet requires root; run sudo python3 scripts/meshpay.py run radio-base')
    if output.exists():parser.error(f'refusing to overwrite {output}')
    check('radio',native=True)
    if args.check_only:return
    subprocess.run(['bash',str(ROOT/'scripts/install_wifi6_emulator_stack.sh')],cwd=ROOT,check=True)
    output.mkdir(parents=True)
    def run(module,*arguments):subprocess.run([sys.executable,'-m',module,*map(str,arguments)],cwd=ROOT,check=True)
    preflight=output/'preflight_heldout'
    run('meshpay.experiments.radio.calibration','--output',preflight)
    run('meshpay.experiments.radio.base','--seed',101,'--preflight',preflight/'PASS.json','--output-root',output/'20clients_seed101')
    mobile=output/'20clients_seed101/radio-v2/base_ax5_audit_r3_20c_8a_2tps_540s_60s_seed101'
    run('meshpay.analysis.reporting.radio','--run',mobile,'--preflight',preflight,'--output',output/'figures')
    run('meshpay.analysis.reporting.radio_slides','--figures',output/'figures')
    print(f'Approved run and slides completed. Artifacts: {output}')

if __name__=='__main__':main()
