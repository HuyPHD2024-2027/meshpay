"""Publish explicitly registered figures and compile their LaTeX consumers."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from experiments.paths import ROOT

MANIFEST=ROOT/'experiments/studies/publications.json'

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def latex_root():return Path(os.environ.get('MESHPAY_LATEX_ROOT',ROOT.parent/'Latex'))

def validate(target):
    manifest=json.loads(MANIFEST.read_text())['publications'][target]
    errors=[]
    for asset in manifest['assets']:
        path=ROOT/asset['canonical']
        if not path.is_file():errors.append(f'missing canonical asset: {path}')
        elif digest(path)!=asset['sha256']:errors.append(f'asset changed without provenance update: {path}')
    for source in manifest['sources']:
        if not (latex_root()/source).is_file():errors.append(f'missing LaTeX source: {source}')
    if errors:raise ValueError('\n'.join(errors))
    return manifest

def publish(target,*,compile_pdf=True):
    manifest=validate(target);base=latex_root()
    if not compile_pdf:
        print(json.dumps(dict(target=target,assets=len(manifest['assets']),sources=len(manifest['sources']),status='ASSET_INTEGRITY_PASS',
            evidence_note='Integrity checks do not certify measurement accuracy; see per-asset evidence status.'),indent=2));return
    for asset in manifest['assets']:
        destination=base/asset['destination'];destination.parent.mkdir(parents=True,exist_ok=True)
        if not destination.exists() or digest(destination)!=asset['sha256']:
            shutil.copy2(ROOT/asset['canonical'],destination)
    entry=base/manifest['entry']
    subprocess.run(['latexmk','-pdf','-interaction=nonstopmode','-halt-on-error',entry.name],cwd=entry.parent,check=True)
    print(entry.with_suffix('.pdf'))
