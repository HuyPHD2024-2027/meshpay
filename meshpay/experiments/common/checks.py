"""Run checks with the invoking user's test dependencies under sudo."""
from __future__ import annotations
import os
import subprocess
import sys
from meshpay.paths import ROOT

RADIO_TESTS = ['tests/unit/radio','tests/integration/radio','tests/integration/liveness',
               'tests/unit/benchmark/test_benchmark_configuration_fidelity.py']

def check(group='all',native=False):
    if group in ('layout','all'):
        from meshpay.experiments.common.layout import check_layout
        import json
        print(json.dumps(check_layout(), indent=2), flush=True)
    if group=='layout':
        if native:
            subprocess.run([sys.executable,'-m','meshpay.experiments.radio.native'],cwd=ROOT,check=True)
        return
    command=[sys.executable,'-m','pytest','-q',*(RADIO_TESTS if group=='radio' else ['tests'])]
    if os.geteuid()==0 and os.environ.get('SUDO_USER') not in (None,'root'):
        command=['runuser','-u',os.environ['SUDO_USER'],'--',*command]
    subprocess.run(command,cwd=ROOT,check=True)
    if native:
        subprocess.run([sys.executable,'-m','meshpay.experiments.radio.native'],cwd=ROOT,check=True)
