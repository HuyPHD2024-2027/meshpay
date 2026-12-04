"""Publish explicitly registered figures and compile their LaTeX consumers."""
from __future__ import annotations
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
from experiments.paths import ROOT

MANIFEST=ROOT/'experiments/studies/publications.json'

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def latex_root():return Path(os.environ.get('MESHPAY_LATEX_ROOT',ROOT.parent/'Latex'))

def restore_assets(target="all"):
    """Restore missing historical assets from Git, verifying the recorded digest.

    No archive directory is tracked. Never replace a local generated figure.
    """
    publications=json.loads(MANIFEST.read_text())["publications"]
    targets=publications.values() if target=="all" else [publications[target]]
    restored=set()
    seen=set()
    for publication in targets:
        for asset in publication["assets"]:
            path=ROOT/asset["canonical"]
            if not path.resolve().is_relative_to((ROOT/"results").resolve()):
                raise ValueError(f"asset outside results: {path}")
            if path in seen:
                continue
            seen.add(path)
            if path.exists():
                if digest(path)!=asset["sha256"]:
                    raise ValueError(f"local asset differs; refusing to overwrite: {path}")
                continue
            commit=asset.get("snapshot_commit")
            if not commit:
                raise ValueError(f"no historical snapshot for {path}; regenerate from its recorded study")
            if not re.fullmatch(r"[0-9a-f]{40}",commit):
                raise ValueError("invalid historical commit")
            data=subprocess.check_output(
                ["git","show",f"{commit}:{asset['canonical']}"],cwd=ROOT)
            if hashlib.sha256(data).hexdigest()!=asset["sha256"]:
                raise ValueError(f"historical asset hash mismatch: {path}")
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
            restored.add(path)
    return len(restored)

def validate(target):
    manifest=json.loads(MANIFEST.read_text())['publications'][target]
    errors=[]
    for asset in manifest['assets']:
        path=ROOT/asset['canonical']
        if not path.is_file():errors.append(f'missing canonical asset: {path}; run restore-assets or regenerate the recorded study')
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
