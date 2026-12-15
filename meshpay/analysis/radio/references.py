#!/usr/bin/env python3
"""Export audited isolated/two/three-active-station references, no measurements."""
import argparse
import csv
import json
from pathlib import Path
import sys
from meshpay.paths import ROOT
from meshpay.models.radio.audited import attempt,saturated,ppdu_us,payload_psdu

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    # Retain this legacy declared-PSDU reference without claiming these are
    # the packetization or padding of current TCP exchanges.
    declared=[502,502,2908,158]
    result=dict(revision='ax5-audit-r3',kind='analytical references; no measured samples',
        declared_psdu_bytes=declared,
        declared_four_transmission_rf_us=sum(attempt(p)['rf_us'] for p in declared),
        declared_four_transmission_mean_service_us=sum(attempt(p)['mean_service_us'] for p in declared),
        current_padded_psdu_bytes=[payload_psdu(p) for p in (408,408,2720,64)],
        bianchi_source='https://doi.org/10.1109/49.840210',rows=[saturated(n,502) for n in (1,2,3)])
    (args.output/'references.json').write_text(json.dumps(result,indent=2)+'\n')
    with (args.output/'bianchi.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(result['rows'][0]));writer.writeheader();writer.writerows(result['rows'])
    with (args.output/'isolated.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['psdu_bytes',*attempt(502)]);writer.writeheader()
        for p in declared:writer.writerow(dict(psdu_bytes=p,**attempt(p)))
    print(json.dumps(result,indent=2))
if __name__=='__main__':main()
