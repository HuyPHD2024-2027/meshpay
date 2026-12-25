"""Preview or run the first equal-payload campaign. No execution without --run."""
import argparse
import hashlib
import fcntl
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tarfile

from .icdcs_recovery import StopCampaign, recover, wait_ready
from .icdcs_load import MIN_FREE, write_json
from .icdcs_phase2 import ROOT, plan, source_digest, validate

ARCHIVE = Path("/mnt/windows/MeshPay-ICDCS2027/three-protocol-v1")
OUT = ROOT/"results/icdcs27/three-protocol-v1"
PROTOCOLS = ("epidemic","rapid","qae")


def cells(suite):
    for seed in (range(30,33) if suite=="pilot" else range(20,30)):
        scenarios = ["reference"]
        if suite=="pilot":
            scenarios += ["small","tight"]
            if seed==30:
                scenarios.append("infeasible")
        for scenario in scenarios:
            order = list(PROTOCOLS)
            random.Random(f"three-{seed}-{scenario}").shuffle(order)
            for protocol in order:
                yield seed,scenario,protocol


def make(root,suite,cell,digest):
    seed,scenario,protocol = cell
    dest = root/"active"/suite/f"{seed}-{scenario}-{protocol}"
    cap = (16 if scenario=="small" else 128)*1024
    _,spec = plan(root,seed,0,"full" if protocol=="qae" else "off",cap)
    spec["environment"]["PYTHONPATH"]=str(ROOT)
    cmd = spec["command"]
    routing = "rapid_deadline" if protocol=="rapid" else "epidemic"
    spec.update(protocol=protocol,scenario=scenario,routing=routing,source_sha256=digest,
                exchange=2 if scenario=="tight" else 64,host=platform.node())
    for name,value in (("--log-dir",dest/"run-0000"),("--routing",routing),
                       ("--max-bundles-per-exchange",spec["exchange"])):
        cmd[cmd.index(name)+1] = str(value)
    if scenario=="infeasible":
        spec["validators"] = ["auth1","auth2","auth3"]
        spec["profile"] = dict(activation="always",behavior="silent")
        cmd.extend(["--byzantine-config",str(dest/"actors.json")])
    return dest,spec


def sha(stream):
    digest=hashlib.sha256()
    for block in iter(lambda:stream.read(1024*1024),b""):
        digest.update(block)
    return digest.hexdigest()


def checksum(path):
    with path.open("rb") as stream:
        return sha(stream)


def archive(dest,path):
    files = {f.relative_to(dest).as_posix():checksum(f) for f in dest.rglob("*")
             if f.is_file() and not f.is_symlink()}
    tmp = path.with_suffix(".partial")
    with tarfile.open(tmp,"x:gz",compresslevel=1) as tar:
        for name in sorted(files):
            tar.add(dest/name,arcname=name,recursive=False)
    with tmp.open("rb") as stream:
        os.fsync(stream.fileno())
    verify_files(tmp,files)
    if path.exists():
        raise StopCampaign(f"Archive collision {path}")
    tmp.rename(path)
    return dict(path=str(path),sha256=checksum(path),files=files)


def verify_files(path,files):
    with tarfile.open(path,"r:gz") as tar:
        actual = {m.name:sha(tar.extractfile(m)) for m in tar if m.isfile()}
    if actual!=files:
        raise StopCampaign(f"Archive mismatch {path}")


def resume_archive(dest,target):
    files = {f.relative_to(dest).as_posix():checksum(f) for f in dest.rglob("*")
             if f.is_file() and not f.is_symlink()}
    verify_files(target,files)
    return dict(path=str(target),sha256=checksum(target),files=files)


def run(args,suite,digest):
    results=[]
    sequences={}
    for cell in cells(suite):
        dest,spec = make(args.out,suite,cell,digest)
        if not args.run:
            print(json.dumps(spec))
            continue
        if args.recover:
            wait_ready()
            if not Path("/mnt/windows").is_mount():
                raise StopCampaign("Windows archive volume disconnected")
        target=args.archive_root/suite/(dest.name+".tar.gz")
        index=args.out/"archive-index"/suite/(dest.name+".json")
        if source_digest()!=digest:
            raise SystemExit("Source changed during campaign")
        if index.exists():
            cached=json.loads(index.read_text())
            if (cached["manifest"]!=spec or cached["archive"]["path"]!=str(target)
                    or checksum(target)!=cached["archive"]["sha256"]):
                raise SystemExit(f"Cannot resume {index}")
            result=cached["result"]
        else:
            sealed = args.recover and recover(dest,target,spec,args.out)
            if not args.recover and (target.exists() or dest.exists() or target.with_suffix(".partial").exists()):
                raise SystemExit(f"Preserved incomplete run {dest}. Inspect before retrying.")
            for folder in (args.out,target.parent,index.parent):
                folder.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(folder).free < MIN_FREE+512*1024**2:
                    raise SystemExit(f"Insufficient free space at {folder}")
            if sealed:
                result=json.loads((dest/"completed.json").read_text())
                if result["issues"] or result["seed"]!=spec["seed"] or result["protocol"]!=spec["protocol"]:
                    raise StopCampaign(f"Invalid cached measurement at {dest}")
            else:
                dest.mkdir(parents=True)
                write_json(dest/"manifest.json",spec)
                if spec["validators"]:
                    write_json(dest/"actors.json",dict(authorities=dict(
                        selection=dict(names=spec["validators"]),profile=spec["profile"])))
                print(dest,flush=True)
                with (dest/"console.log").open("x") as log:
                    subprocess.run(spec["command"],cwd=ROOT,timeout=900 if args.recover else None,env={**os.environ,**spec["environment"]},
                                   stdout=log,stderr=subprocess.STDOUT,check=True)
                try:
                    result=validate(dest/"run-0000",spec)
                except (ValueError, KeyError, AssertionError) as exc:
                    (dest/"invalid.txt").write_text(str(exc))
                    raise StopCampaign(f"Validation failed at {dest}: {exc}") from exc
                write_json(dest/"completed.json",result)
            if not Path("/mnt/windows").is_mount():
                raise StopCampaign("Archive unmounted. Measurement retained.")
            info=resume_archive(dest,target) if target.exists() else archive(dest,target)
            write_json(index,dict(manifest=spec,result=result,archive=info))
            if checksum(target)!=info["sha256"]:
                raise ValueError(target)
            shutil.rmtree(dest)
        seq=result["requester_sequence"]
        if sequences.setdefault(cell[0],seq)!=seq or result["issues"]:
            raise ValueError(cell)
        results.append(result)
    if args.run:
        sizes=[p.stat().st_size for p in (args.archive_root/suite).glob("*.tar.gz")]
        write_json(args.out/(suite+".json"),dict(source_sha256=digest,cells=results,
                   projected_next_30_bytes=30*max(sizes)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite",choices=["pilot","baseline"],default="pilot")
    parser.add_argument("--out",type=Path,default=OUT)
    parser.add_argument("--archive-root",type=Path,default=ARCHIVE)
    parser.add_argument("--recover",action="store_true",help="Preserve and retry interrupted attempts")
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--include-pilots",action="store_true",
                        help="Run or resume all pilots before starting baseline")
    args=parser.parse_args()
    args.out=args.out.resolve()
    args.archive_root=args.archive_root.resolve()
    digest=source_digest()
    if args.include_pilots and args.suite!="baseline":
        parser.error("--include-pilots requires --suite baseline")
    if args.include_pilots and not args.run:
        run(args,"pilot",digest)
    if args.run:
        if os.geteuid()!=0 or not Path("/mnt/windows").is_mount():
            parser.error("Live runs require root and the mounted Windows archive")
        if not args.archive_root.is_relative_to("/mnt/windows"):
            parser.error("Archive must be on the mounted Windows volume")
        args.out.mkdir(parents=True,exist_ok=True)
        lock=(args.out/".campaign.lock").open("a")
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("A campaign already owns this output directory")
        if args.recover:
            frozen=args.out/"source.sha256"
            if frozen.exists() and frozen.read_text()!=digest:
                raise StopCampaign("Source changed since launch. Use the original revision.")
            if not frozen.exists():
                frozen.write_text(digest)
        if args.suite=="baseline":
            if args.include_pilots:
                run(args,"pilot",digest)
            report=json.loads((args.out/"pilot.json").read_text())
            if report["source_sha256"]!=digest or len(report["cells"])!=30:
                parser.error("Complete matching pilots first")
            if not args.include_pilots:
                run(args,"pilot",digest)
            remaining=sum(not (args.out/"archive-index"/"baseline"/f"{seed}-{scenario}-{protocol}.json").exists()
                          for seed,scenario,protocol in cells("baseline"))
            if shutil.disk_usage(args.archive_root).free < MIN_FREE + remaining*report["projected_next_30_bytes"]/30:
                parser.error("Insufficient archive space based on observed pilot sizes")
    run(args,args.suite,digest)


if __name__=="__main__":
    main()
