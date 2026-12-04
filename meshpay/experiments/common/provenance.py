#!/usr/bin/env python3
"""Hash radio inputs and executable; reject an installation built from stale inputs."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from meshpay.paths import ROOT, NATIVE_ROOT
REVISION='ax5-audit-r3'
PER_MODEL='approx-configured-he-mcs-ber-punctured-fec-v1'

def sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def source_hashes(source=None):
    source=Path(source or os.environ.get('WMEDIUMD_DIR',ROOT.parent/'wmediumd'))
    paths=list((source/'wmediumd').glob('*.c'))+list((source/'wmediumd').glob('*.h'))
    paths+=list((source/'wmediumd').glob('Makefile*'))+list((source/'wmediumd').glob('*.inc'))
    result={'native/'+p.name:sha256(p) for p in paths}
    # Stable source identities retain native fingerprints across directory moves.
    for p in sorted((NATIVE_ROOT/'patches').glob('wmediumd*.patch')):
        result['scripts/patches/'+p.name]=sha256(p)
    for name in ('contention_v2.h','wmediumd_radio_v2.inc'):
        p=NATIVE_ROOT/name
        result['scripts/radio_exchange/'+p.name]=sha256(p)
    if not paths: raise RuntimeError(f'missing native sources in {source}')
    return result

def fingerprint(source=None):
    return hashlib.sha256(json.dumps(source_hashes(source),sort_keys=True).encode()).hexdigest()

def capture(directory,config,*,require_current=True):
    binary=Path(shutil.which('wmediumd') or '/usr/bin/wmediumd').resolve()
    expected=fingerprint()
    stamp=Path(str(binary)+'.meshpay-source-sha256')
    checksum=Path(str(binary)+'.meshpay-binary-sha256')
    actual=sha256(binary)
    if require_current and (not stamp.exists() or stamp.read_text().strip()!=expected or
                            not checksum.exists() or checksum.read_text().split()[0]!=actual):
        raise RuntimeError('stale or unverified native installation; run sudo bash scripts/install_wifi6_emulator_stack.sh')
    report=dict(schema_version=3,revision=REVISION,per_model=PER_MODEL,
        executable=str(binary),executable_sha256=actual,
        version=subprocess.check_output([str(binary),'-V'],text=True).strip(),
        source_fingerprint=expected,source_hashes=source_hashes(),
        native_source_locations=dict(adapter="meshpay/network/wifi6/native",patches="meshpay/network/wifi6/native/patches"),
        frozen_prediction_sha256=sha256(Path(directory)/"frozen_prediction.json") if (Path(directory)/"frozen_prediction.json").exists() else None,
        analysis_hashes={str(p.relative_to(ROOT)):sha256(p) for base in (ROOT/"meshpay/models/radio",ROOT/"meshpay/analysis/radio",ROOT/"meshpay/experiments/radio",ROOT/"meshpay/analysis/reporting") for p in base.glob("*.py")},
        environment={k:v for k,v in sorted(os.environ.items()) if k.startswith(('WMEDIUMD_','MESHPAY_RADIO_'))},
        clock_anchor=dict(wall_ns=__import__("time").time_ns(),monotonic_ns=__import__("time").monotonic_ns()),
        runtime_hashes={name:sha256(ROOT/name) for name in (
            'meshpay/dtn/router.py','meshpay/dtn/transport.py','meshpay/dtn/discovery.py','meshpay/dtn/wire.py','meshpay/telemetry/radio_trace.py','meshpay/telemetry/tracing.py','examples/meshpay_benchmark.py','meshpay/experiments/benchmark/runner.py',
            'meshpay/experiments/benchmark/scenarios.py','meshpay/network/wifi6/emulator.py',
            'scripts/install_wifi6_emulator_stack.sh')},
        kernel=platform.release(),python=sys.version,radio_parameters=config,
        assumptions=dict(preamble_us=44,packet_extension_us=8,service_bits=16,tail_bits=6,
            coding='single-stream BCC timing approximation; punctured FEC PER approximation',
            delimiter_bytes=4,fcs_bytes=4,mpdu_alignment_bytes=4,
            he_response='ideal compressed BlockAck, 32 B at legacy OFDM 24 Mb/s: 32 us',
            legacy_response='ideal ACK, 14 B at OFDM 24 Mb/s: 28 us',
            sifs_us=16,failure_timeout_us=75,response_errors='not independently modeled',
            aggregation='aggregate-wide reception, no selective BlockAck'))
    path=Path(directory)/'radio_provenance.json'
    with path.open('x') as stream: stream.write(json.dumps(report,indent=2)+'\n')
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path)
    parser.add_argument('--fingerprint',action='store_true',required=True)
    args=parser.parse_args()
    print(fingerprint(args.source))
