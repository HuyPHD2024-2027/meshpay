#!/usr/bin/env python3
"""Build patches in /tmp, test actual native header parsing; never install."""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from meshpay.paths import ROOT


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=ROOT.parent/'wmediumd')
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='meshpay-radio-native-') as name:
        stage=Path(name)/'source'
        shutil.copytree(args.source,stage,ignore=shutil.ignore_patterns('.git','*.o','wmediumd.log'))
        c=stage/'wmediumd/wmediumd.c'
        if 'ctx->trace_fp' not in c.read_text():
            parser.error('source must have the existing Wi-Fi 6 + trace patch; installer handles legacy sources')
        for marker,patch in [('stat_unicast_frames_retried','wmediumd_collision_counters.patch'),
                             ('+contention-v2','wmediumd_contention_v2.patch')]:
            if marker not in c.read_text():
                with (ROOT/'meshpay/network/wifi6/native/patches'/patch).open() as stream:
                    subprocess.run(['patch','-d',str(stage),'-p1','--forward'],stdin=stream,check=True)
        if 'get_error_prob_he_mcs' not in (stage/'wmediumd/per.c').read_text():
            with (ROOT/'meshpay/network/wifi6/native/patches/wmediumd_he_per.patch').open() as stream:
                subprocess.run(['patch','-d',str(stage),'-p1','--forward'],stdin=stream,check=True)
        for source in ('contention_v2.h','wmediumd_radio_v2.inc'):
            shutil.copy2(ROOT/'meshpay/network/wifi6/native'/source,stage/'wmediumd'/source)
        subprocess.run(['make','-C',str(stage/'wmediumd'),'-B','-j2'],check=True)
        objects=sorted(str(p) for p in (stage/'wmediumd').glob('*.o') if p.name!='wmediumd.o')
        binary=Path(name)/'trace-test';archive=Path(name)/'trace.jsonl.gz'
        includes=subprocess.check_output(['pkg-config','--cflags','libnl-3.0'],text=True).split()
        libs=subprocess.check_output(['pkg-config','--libs','libnl-3.0','libnl-genl-3.0'],text=True).split()
        subprocess.run(['cc','-g','-std=gnu11','-DCONFIG_LIBNL30','-DVERSION_STR="test"',
            '-DWMEDIUMD_SOURCE="'+str(c)+'"',*includes,str(ROOT/'tests/integration/native/native_trace_test.c'),
            *objects,'-levent','-lm','-lz','-lconfig','-lpthread',*libs,'-o',str(binary)],check=True)
        subprocess.run([str(binary),str(archive)],check=True)
        with gzip.open(archive,'rt') as stream:rows=[json.loads(line) for line in stream]
        assert len(rows)==4
        assert rows[0]['tcp']==rows[1]['tcp']
        assert rows[0]['tcp']['seq']==101 and rows[0]['tcp']['payload_bytes']==10
        assert rows[2]['tcp']['payload_bytes']==0
        assert 'tcp' not in rows[3]
        print('Native build, TCP ranges, retransmissions, ACK and protected-frame exclusion: PASS')


if __name__=='__main__':main()
