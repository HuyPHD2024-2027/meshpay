#!/usr/bin/env python3
"""Install the six explicitly selected audit figures and compile the entire deck."""
from __future__ import annotations
from experiments.paths import ROOT, SLIDES_ROOT, FIGURES_ROOT
import argparse
import hashlib
import json
import re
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
        if not (a.figures/f'{name}.png').is_file():p.error(f'missing {name}.png')
    if not (a.figures/'status.json').is_file():p.error('missing status.json')
    # Do not silently compile old PDF panels when new measurements are PNG.
    pattern = re.compile(r'(?<![A-Za-z0-9_])(?:' + '|'.join(map(re.escape,names)) + r')\.pdf\b')
    for source in (a.slides/'radio_exchange_audit_r3.tex', a.slides/'wifi6_and_scheduling.tex'):
        if source.is_file() and pattern.search(source.read_text()):
            p.error(f'{source}: replace radio panel .pdf references with .png before publishing')
    if any((a.slides/'radio_exchange_audit_r3'/f'{name}.pdf').exists() for name in names):
        p.error('Move old radio panel PDFs out of radio_exchange_audit_r3 before publishing PNGs; extensionless LaTeX references may otherwise prefer stale PDFs.')
    destination=a.slides/'radio_exchange_audit_r3';destination.mkdir(exist_ok=True)
    canonical=FIGURES_ROOT/'wifi6_slides';canonical.mkdir(parents=True,exist_ok=True)
    original=a.slides/'wifi6_and_scheduling.pdf'
    backup=a.slides/'wifi6_and_scheduling.pre_ax5_audit_r3.pdf'
    if original.exists() and not backup.exists():shutil.copy2(original,backup)
    for name in names:
        source=a.figures/f'{name}.png'
        for target in (destination/source.name,canonical/source.name):
            if source.resolve()!=target.resolve():shutil.copy2(source,target)
    for target in (destination/'status.json',canonical/'status.json'):
        if (a.figures/'status.json').resolve()!=target.resolve():shutil.copy2(a.figures/'status.json',target)
    manifest_path=ROOT/'experiments/studies/publications.json'
    manifest=json.loads(manifest_path.read_text())
    status=json.loads((a.figures/'status.json').read_text())
    for asset in manifest['publications']['wifi6-slides']['assets']:
        name=Path(asset['destination']).with_suffix('.png').name
        asset['destination']=str(Path(asset['destination']).with_suffix('.png'))
        asset['canonical']=str((canonical/name).relative_to(ROOT))
        asset.pop('snapshot_commit',None)
        asset['sha256']=hashlib.sha256((canonical/name).read_bytes()).hexdigest()
        asset['evidence_status']='measured_emulator_run' if status.get('status')=='MEASURED' else 'pending_measurement'
        asset['run']=status.get('run')
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
    subprocess.run(['latexmk','-pdf','-interaction=nonstopmode','-halt-on-error','wifi6_and_scheduling.tex'],cwd=a.slides,check=True)

if __name__=='__main__':main()
