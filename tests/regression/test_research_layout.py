from __future__ import annotations
import ast
import json
from pathlib import Path
import subprocess
import sys
import pytest
from experiments.paths import ROOT


def test_public_workflow_is_rootless_to_inspect_and_keeps_approved_scope():
    report=json.loads(subprocess.check_output([sys.executable,str(ROOT/'scripts/meshpay.py'),'run','radio-base','--dry-run'],text=True))
    assert (report['clients'],report['authorities'],report['seed'])==(20,8,101)
    assert (report['generation_seconds'],report['settlement_seconds'])==(540,60)
    assert report['stages']==['checks','install','calibration','mobile','figures','slides']


def test_catalog_preserves_raw_files_and_does_not_promote_process_pass(tmp_path):
    from experiments.common.catalog import index_runs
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
    from analysis.reporting import publication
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
    for directory in ('dtn','meshpay','experiments','analysis'):
        for path in (ROOT/directory).rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text())):
                imports=[node.module] if isinstance(node,ast.ImportFrom) else [n.name for n in node.names] if isinstance(node,ast.Import) else []
                if any(name and name.split('.')[0]=='scripts' for name in imports):violations.append(str(path.relative_to(ROOT)))
    assert not violations


def test_router_keeps_wire_api_and_method_dispatch():
    from dtn.router import DTNRouter,_encode_message,_decode_message
    from dtn import wire
    from dtn.transport import TCPExchangeMixin
    from dtn.discovery import ContactDiscoveryMixin
    assert _encode_message is wire._encode_message
    assert _decode_message(_encode_message({'type':'summary','ids':[]}))=={'type':'summary','ids':[]}
    assert DTNRouter.exchange_with_peer is TCPExchangeMixin.exchange_with_peer
    assert DTNRouter._handle_discovery_message is ContactDiscoveryMixin._handle_discovery_message
