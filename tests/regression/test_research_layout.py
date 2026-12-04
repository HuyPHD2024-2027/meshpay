from __future__ import annotations
import ast
import json
from pathlib import Path
import subprocess
import sys
import pytest
from meshpay.paths import ROOT


def test_public_workflow_is_rootless_to_inspect_and_keeps_approved_scope():
    report=json.loads(subprocess.check_output([sys.executable,str(ROOT/'scripts/meshpay.py'),'run','radio-base','--dry-run'],text=True))
    assert (report['clients'],report['authorities'],report['seed'])==(20,8,101)
    assert (report['generation_seconds'],report['settlement_seconds'])==(540,60)
    assert report['stages']==['checks','install','calibration','mobile','figures','slides']


def test_catalog_preserves_raw_files_and_does_not_promote_process_pass(tmp_path):
    from meshpay.experiments.common.catalog import index_runs
    run=tmp_path/'raw/study/run';run.mkdir(parents=True)
    (run/'btvn_run_status.json').write_text(json.dumps({'status':'PASS'}))
    (run/'benchmark_config.json').write_text(json.dumps({'clients':20,'authorities':8,'seed':101}))
    (run/'btvn_metrics.json').write_text(json.dumps({'n_created':10,'n_certified_60s':0}))
    before={p.name:p.read_bytes() for p in run.iterdir()}
    result=index_runs(tmp_path/'raw',tmp_path/'catalog.json')
    assert result['runs'][0]['recorded_status']=='PASS'
    assert result['runs'][0]['scientific_validity'] is None
    assert before=={p.name:p.read_bytes() for p in run.iterdir()}
    (run/'radio_run_validity.json').write_text(json.dumps({'run_valid':False}))
    assert index_runs(tmp_path/'raw',tmp_path/'catalog.json')['runs'][0]['scientific_validity'] is False


def test_publication_rejects_changed_assets_without_rewriting_them(tmp_path,monkeypatch):
    from meshpay.analysis.reporting import publication
    asset=tmp_path/'figure.png';asset.write_bytes(b'publication reference bytes')
    source=tmp_path/'main.tex';source.write_text('source')
    manifest=tmp_path/'publications.json'
    manifest.write_text(json.dumps({'publications':{'paper':{'sources':['main.tex'],'assets':[
        {'canonical':'figure.png','sha256':publication.digest(asset)}]}}}))
    monkeypatch.setattr(publication,'ROOT',tmp_path)
    monkeypatch.setattr(publication,'MANIFEST',manifest)
    monkeypatch.setattr(publication,'latex_root',lambda:tmp_path)
    assert publication.validate('paper')['sources']==['main.tex']
    asset.write_bytes(b'changed without provenance')
    with pytest.raises(ValueError,match='without provenance'):publication.validate('paper')
    assert asset.read_bytes()==b'changed without provenance'


def test_runtime_and_analysis_do_not_import_executable_scripts():
    violations=[]
    for directory in ('meshpay',):
        for path in (ROOT/directory).rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text())):
                imports=[node.module] if isinstance(node,ast.ImportFrom) else [n.name for n in node.names] if isinstance(node,ast.Import) else []
                if any(name and name.split('.')[0]=='scripts' for name in imports):violations.append(str(path.relative_to(ROOT)))
    assert not violations


def test_router_keeps_wire_api_and_method_dispatch():
    from meshpay.dtn.router import DTNRouter,_encode_message,_decode_message
    from meshpay.dtn import wire
    from meshpay.dtn.transport import TCPExchangeMixin
    from meshpay.dtn.discovery import ContactDiscoveryMixin
    assert _encode_message is wire._encode_message
    assert _decode_message(_encode_message({'type':'summary','ids':[]}))=={'type':'summary','ids':[]}
    assert DTNRouter.exchange_with_peer is TCPExchangeMixin.exchange_with_peer
    assert DTNRouter._handle_discovery_message is ContactDiscoveryMixin._handle_discovery_message


def test_publication_assets_use_local_results():
    manifest=json.loads((ROOT/'configs/studies/publications.json').read_text())
    for publication in manifest['publications'].values():
        for asset in publication['assets']:
            path=ROOT/asset['canonical']
            assert path.resolve().is_relative_to((ROOT/'results').resolve())
            assert len(asset['sha256'])==64
            if 'snapshot_commit' in asset:
                assert len(asset['snapshot_commit'])==40
            if path.exists():
                from meshpay.analysis.reporting.publication import digest
                assert digest(path)==asset['sha256']


def test_restore_assets_checks_digest_and_never_overwrites(tmp_path, monkeypatch):
    from meshpay.analysis.reporting import publication
    import hashlib
    data=b'historical figure bytes'
    relative='results/figures/reference.png'
    manifest=tmp_path/'publications.json'
    asset={'canonical':relative,'sha256':hashlib.sha256(data).hexdigest(),
           'snapshot_commit':'a'*40}
    manifest.write_text(json.dumps({'publications':{'paper':{'assets':[asset]}}}))
    monkeypatch.setattr(publication,'ROOT',tmp_path)
    monkeypatch.setattr(publication,'MANIFEST',manifest)
    calls=[]
    def read_git(command, *, cwd):
        calls.append(command)
        assert cwd==tmp_path
        assert command==['git','show','a'*40+':'+relative]
        return data
    monkeypatch.setattr(publication.subprocess,'check_output',read_git)
    assert publication.restore_assets('paper')==1
    assert (tmp_path/relative).read_bytes()==data
    assert publication.restore_assets('paper')==0
    assert len(calls)==1
    (tmp_path/relative).write_bytes(b'local new figure')
    with pytest.raises(ValueError,match='refusing to overwrite'):
        publication.restore_assets('paper')
    assert (tmp_path/relative).read_bytes()==b'local new figure'
    (tmp_path/relative).unlink()
    monkeypatch.setattr(publication.subprocess,'check_output',lambda *a,**k: b'corrupt')
    with pytest.raises(ValueError,match='hash mismatch'):
        publication.restore_assets('paper')
    assert not (tmp_path/relative).exists()


def test_no_legacy_image_formats_in_active_curated_assets():
    from meshpay.paths import FIGURES_ROOT
    for path in FIGURES_ROOT.rglob('*'):
        if path.is_file():
            assert path.suffix.lower() not in {'.pdf','.jpg','.jpeg'},path


def test_pending_radio_panels_export_png_only(tmp_path,monkeypatch):
    from meshpay.analysis.reporting import radio
    out=tmp_path/'figures'
    monkeypatch.setattr(sys,'argv',['radio','--pending','--output',str(out)])
    radio.main()
    assert {p.stem for p in out.glob('*.png')}==set(radio.NAMES)
    assert not list(out.glob('*.pdf'))
    assert json.loads((out/'status.json').read_text())['status']=='PENDING_ROOT_EXECUTION'


def test_canonical_package_layout():
    from meshpay.experiments.common.layout import check_layout
    result = check_layout()
    assert result["status"] == "PASS"
    assert result["python_files"] > 0


def test_canonical_cli_catalog_and_compatibility_wrapper():
    canonical = subprocess.check_output([sys.executable, "-m", "meshpay", "studies"], cwd=ROOT, text=True)
    wrapper = subprocess.check_output([sys.executable, str(ROOT / "scripts/meshpay.py"), "studies"], cwd=ROOT, text=True)
    assert canonical == wrapper
    assert "radio-base" in canonical
