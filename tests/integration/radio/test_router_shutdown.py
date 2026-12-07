from __future__ import annotations
import gzip
import json
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import pytest
from meshpay.paths import ROOT


@pytest.mark.parametrize('module,router_class',[
    ('meshpay.dtn.router','DTNRouter'),('meshpay.dtn.routing.epidemic','EpidemicRouter'),
    ('meshpay.dtn.routing.spray_and_wait','SprayAndWaitRouter'),('meshpay.dtn.routing.prophet','ProphetRouter')])
def test_policy_entrypoint_sigterm_closes_gzip_trace(tmp_path,module,router_class):
    # Exercise each real entrypoint with a minimal run loop; no wireless/root.
    script=tmp_path/'worker.py';trace=tmp_path/'router.jsonl.gz';ready=tmp_path/'ready'
    script.write_text('''import importlib,sys,time
from pathlib import Path
from meshpay.telemetry.tracing import EventWriter,TraceContext
from types import SimpleNamespace
module=importlib.import_module(sys.argv[1])
class Stub:
    def __init__(self,**kwargs):
        self.running=True
        self.trace=SimpleNamespace(writer=EventWriter(Path(sys.argv[3]),TraceContext('shutdown',101,'sta1','user','router')))
    def run(self):
        self.trace.writer.emit({'event':'observed'})
        Path(sys.argv[4]).write_text('ready')
        while self.running:time.sleep(.01)
setattr(module,sys.argv[2],Stub)
sys.argv=['router','--node','sta1','--store','unused']
module.main()
''')
    # Preserve the arguments before the entrypoint gets its own argparse argv.
    text=script.read_text().replace('module=importlib.import_module(sys.argv[1])','parameters=list(sys.argv)\nmodule=importlib.import_module(parameters[1])').replace('Path(sys.argv[3])','Path(parameters[3])').replace('Path(sys.argv[4])','Path(parameters[4])')
    script.write_text("import sys\nsys.path.insert(0,"+repr(str(ROOT))+")\n"+text)
    proc=subprocess.Popen([sys.executable,str(script),module,router_class,str(trace),str(ready)],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        deadline=time.monotonic()+5
        while not ready.exists():
            if proc.poll() is not None or time.monotonic()>deadline:
                raise AssertionError(proc.communicate(timeout=1))
            time.sleep(.02)
        proc.terminate();stdout,stderr=proc.communicate(timeout=3)
        assert proc.returncode==0,(stdout,stderr)
        with gzip.open(trace,'rt') as stream:rows=[json.loads(line) for line in stream]
        assert rows[-1]['event']=='trace_ended'
    finally:
        if proc.poll() is None:proc.kill();proc.wait()


def test_runtime_waits_for_owned_daemons_before_fallback_cleanup():
    from meshpay.cli.meshpay_cli import MeshPayRuntime
    events=[]
    class Process:
        def poll(self):return None
        def terminate(self):events.append('signal')
        def wait(self,timeout):events.append('wait')
    node=SimpleNamespace(name='sta1')
    runtime=MeshPayRuntime.__new__(MeshPayRuntime)
    runtime.processes=[(node,Process())];runtime.nodes=[node]
    runtime.node_cmd=lambda *_args:events.append('fallback')
    runtime.stop_dtn_routers()
    assert events==['signal','wait']
    assert runtime.processes==[]

def test_runtime_launch_handle_owns_the_python_daemon(tmp_path):
    from meshpay.cli.meshpay_cli import MeshPayRuntime
    worker=tmp_path/'daemon.py';ready=tmp_path/'pid';closed=tmp_path/'closed'
    worker.write_text(f'''import os,signal,time
from pathlib import Path
running=True
def stop(*args):
    global running
    running=False
signal.signal(signal.SIGTERM,stop)
Path({str(ready)!r}).write_text(str(os.getpid()))
while running:time.sleep(.01)
Path({str(closed)!r}).write_text('closed')
''')
    class Node:
        name='sta1'
        def popen(self,*args,**kwargs):return subprocess.Popen(*args,**kwargs)
    node=Node();runtime=MeshPayRuntime.__new__(MeshPayRuntime)
    runtime.nodes=[node];runtime.processes=[];runtime.routing='epidemic';runtime.medium='adhoc'
    runtime.router_file=worker;runtime.trace=None;runtime.discovery_interval=1
    runtime.max_bundles_per_exchange=64;runtime.max_bytes_per_exchange=1048576
    runtime.max_store_bundles=0;runtime.max_store_bytes=0
    runtime.socket_dir=tmp_path;runtime.delivery_socket=tmp_path/'delivery.sock'
    runtime.peer_table=lambda:{};runtime.store_for=lambda _:tmp_path/'store'
    runtime.dtn_log_for=lambda _:tmp_path/'daemon.log'
    runtime.node_cmd=lambda *_:None;runtime.wireless_iface_for=lambda _:'lo'
    runtime.peer_args_for=lambda *_:'';runtime.dtn_env=lambda:{}
    runtime.start_dtn_routers()
    try:
        deadline=time.monotonic()+3
        while not ready.exists():
            assert time.monotonic()<deadline
            time.sleep(.02)
        assert int(ready.read_text())==runtime.processes[0][1].pid
        runtime.stop_dtn_routers()
        assert closed.read_text()=='closed'
    finally:
        for _,proc in runtime.processes:
            if proc.poll() is None:proc.kill();proc.wait()

def test_radio_session_close_is_a_consistent_concurrent_observation_cutoff(tmp_path):
    import threading
    from meshpay.telemetry.radio_trace import RadioSession
    class Connection:
        def getsockname(self):return ('127.0.0.1',10001)
        def getpeername(self):return ('127.0.0.1',10002)
    session=RadioSession(Connection(),'sta1',True,tmp_path)
    started=threading.Event();errors=[]
    def record():
        try:
            for i in range(500):
                session.message('send',{'type':'summary'},10)
                started.set()
        except Exception as error:errors.append(error)
    thread=threading.Thread(target=record);thread.start();assert started.wait(1)
    session.close();thread.join(2)
    assert not thread.is_alive() and not errors
    session.message('send',{'type':'summary'},10)
    with gzip.open(next(tmp_path.glob('*.gz')),'rt') as stream:rows=[json.loads(line) for line in stream]
    assert rows[-1]['event']=='session_close'
    assert rows[-1]['send_bytes']==10*sum(row['event']=='message' for row in rows)
