#!/usr/bin/env python3
"""Install the six explicitly selected audit figures and compile the entire deck."""
from __future__ import annotations
from experiments.paths import ROOT, SLIDES_ROOT
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--figures',type=Path,required=True)
    p.add_argument('--slides',type=Path,default=SLIDES_ROOT)
    a=p.parse_args()
    names=['01_timing','02_contention','03_phase_failures','04_payment_mac','05_counter_definitions','06_frame_attempts']
    for name in names:
        for suffix in ('png','pdf'):
            if not (a.figures/f'{name}.{suffix}').is_file():p.error(f'missing {name}.{suffix}')
    destination=a.slides/'radio_exchange_audit_r3';destination.mkdir(exist_ok=True)
    canonical=ROOT/'figures/wifi6_slides';canonical.mkdir(parents=True,exist_ok=True)
    original=a.slides/'wifi6_and_scheduling.pdf'
    backup=a.slides/'wifi6_and_scheduling.pre_ax5_audit_r3.pdf'
    if original.exists() and not backup.exists():shutil.copy2(original,backup)
    for name in names:
        for suffix in ('png','pdf'):
            shutil.copy2(a.figures/f'{name}.{suffix}',destination/f'{name}.{suffix}')
            shutil.copy2(a.figures/f'{name}.{suffix}',canonical/f'{name}.{suffix}')
    shutil.copy2(a.figures/'status.json',destination/'status.json')
    shutil.copy2(a.figures/'status.json',canonical/'status.json')
    manifest_path=ROOT/'experiments/studies/publications.json'
    manifest=json.loads(manifest_path.read_text())
    status=json.loads((a.figures/'status.json').read_text())
    for asset in manifest['publications']['wifi6-slides']['assets']:
        name=Path(asset['destination']).name
        asset['canonical']=str((canonical/name).relative_to(ROOT))
        asset['sha256']=hashlib.sha256((canonical/name).read_bytes()).hexdigest()
        asset['evidence_status']='measured_emulator_run' if status.get('status')=='MEASURED' else 'pending_measurement'
        asset['run']=status.get('run')
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
    subprocess.run(['latexmk','-pdf','-interaction=nonstopmode','-halt-on-error','wifi6_and_scheduling.tex'],cwd=a.slides,check=True)

if __name__=='__main__':main()
