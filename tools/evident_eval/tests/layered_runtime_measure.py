"""One attributable cgroup sample through the delivered official build seam."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import types
from unittest.mock import patch


def counters():
    root=Path('/sys/fs/cgroup')
    names=('cpu.stat','cpu.max','cpuset.cpus.effective','memory.current','memory.peak','memory.max')
    return {name:(root/name).read_text().strip() for name in names}


def main():
    sys.path.insert(0,'/code/tools/evident_eval/tests/fixtures/official_runtime')
    from build_case.manifest import BuildSettings
    from build_case.workspace import Workspace
    from tools.evident_eval.layered_official import Capture
    from tools.evident_eval.trace_strategy import STRATEGY_VERSION,syscall_filter
    mode,workload=sys.argv[1:3]
    timings={};raw_trace=bytearray();raw_dropped=0
    if '--instrument' in sys.argv:
        from tools.evident_eval import layered_official
        from tools.evident_eval.trace_capture import TraceSession
        def wrap(owner,name):
            original=getattr(owner,name)
            def measured(*args,**kwargs):
                nonlocal raw_dropped
                began=time.monotonic()
                if name=='_queue_record':
                    raw=args[2]+b'\n'
                    if len(raw_trace)+len(raw)<=4*1024**2:raw_trace.extend(raw)
                    else:raw_dropped+=len(raw)
                try:return original(*args,**kwargs)
                finally:
                    row=timings.setdefault(name,{'calls':0,'seconds':0.0,'max_seconds':0.0})
                    elapsed=time.monotonic()-began;row['calls']+=1;row['seconds']+=elapsed;row['max_seconds']=max(row['max_seconds'],elapsed)
            setattr(owner,name,measured)
        for name in ('prepare','_queue_record','_flush_batch','_record','wait','close'):wrap(TraceSession,name)
        wrap(layered_official,'run_target')
    root=Path('/work');recipe=root/'x.spec';recipe.write_text('# synthetic workload\n')
    script=root/'payload.py'
    script.write_text('''import os,pathlib,subprocess,time
time.sleep(.7)
r=pathlib.Path('/work/data');r.mkdir()
if '''+repr(workload)+'''=='files':
 for n in range(2000):
  p=r/str(n);p.write_bytes(b'synthetic payload');p.read_bytes();p.stat()
else:
 for n in range(24):
  pid=os.fork()
  if pid==0:
   subprocess.run(['/bin/sh','-c','exit 0'],check=True)
   os._exit(0)
  _,status=os.waitpid(pid,0)
  assert status==0
''')
    build=root/'build';build.write_text('#!/bin/sh\nexec /usr/bin/python3 -B /work/payload.py\n');build.chmod(0o755)
    identity=dict(build_id='I07-'+mode+'-'+workload,case_id='synthetic-I07',candidate_hash='fixed',environment='fixed593',
                  origin='baseline',trace_mode=mode,image=sys.argv[3],build_entry={'path':str(build),'sha256':hashlib.sha256(build.read_bytes()).hexdigest()})
    capture=Capture(identity,('/native/loader','--library-path','/native/lib','/native/bin/strace'))
    manifest=types.SimpleNamespace(case_id='synthetic-I07',package_type='rpm',
        build=BuildSettings(recipe,root/'conf',(),'aarch64',90,1,'chroot'))
    before=counters();started=time.monotonic()
    with patch('tools.evident_eval.layered_diagnostics.LayeredDiagnostics.request',side_effect=AssertionError('no automatic diagnostic')) as diagnostic:
        outcome=capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'build.log',build)
    elapsed=time.monotonic()-started;after=counters();capture.sender.close()
    def cpu(value):return int(dict(line.split() for line in value.splitlines())['usage_usec'])
    stats=(capture.trace_snapshot or {}).get('capture',{})
    record=dict(mode=mode,workload=workload,strategy_version=STRATEGY_VERSION,syscall_filter=syscall_filter(mode),
        capture_policy=capture.capture_policy,diagnostic_requests=diagnostic.call_count,
        wall_seconds=elapsed,cpu_seconds=(cpu(after['cpu.stat'])-cpu(before['cpu.stat']))/1e6,
        peak_memory_bytes=int(after['memory.peak']),cgroup_before=before,cgroup_after=after,
        affinity=sorted(os.sched_getaffinity(0)),outcome=capture.outcome,run_outcome_exit=outcome.exit_code,
        trace=capture.trace_snapshot,trace_bytes=stats.get('input_bytes',0) if mode=='off' else stats.get('input_bytes'),
        trace_records=stats.get('records',0) if mode=='off' else stats.get('records'),
        models=0,official_cases=0,timings=timings,raw_probe_dropped_bytes=raw_dropped)
    (root/'measurement.json').write_text(json.dumps(record,indent=2))
    if '--instrument' in sys.argv:(root/'synthetic-raw-trace.bin').write_bytes(raw_trace)
    assert outcome.exit_code==0,record
    diagnostic.assert_not_called()
    assert json.loads((root/'capture-launch.json').read_bytes())['capture_policy']==capture.capture_policy,record
    assert before['cpu.max']=='200000 100000' and after['memory.max']==str(8*1024**3),record
    assert record['affinity']==[0,2] and before['cpuset.cpus.effective']=='0,2',record
    assert record['peak_memory_bytes']>0 and record['cpu_seconds']>0,record
    if mode=='off':assert capture.outcome['observer']['status']=='observation_disabled',record
    else:
        assert capture.outcome['observer']['status']=='attached',record
        assert record['trace_bytes'] is not None and record['trace_bytes']>0,record
        assert record['trace_records'] is not None and record['trace_records']>0,record


if __name__=='__main__':main()
