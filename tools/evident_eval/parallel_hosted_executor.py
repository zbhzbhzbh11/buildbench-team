"""Host-only process isolation for the unchanged frozen Agent executable."""
import copy
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
import time

from . import case_batch as b, case_catalog as c
from .hosted_round_driver import LinuxHostedExecutor


def process_identity(pid):
    try:
        directory=Path('/proc')/str(pid)
        stat=directory/'stat'
        uid=next(line.split()[1:] for line in (directory/'status').read_text().splitlines() if line.startswith('Uid:'))
        if len(uid)!=4 or any(int(value)!=os.getuid() for value in uid):return None
        fields=stat.read_text().rsplit(')',1)[1].split()
        return dict(pid=int(pid),proc_start_ticks=int(fields[19]),pgid=int(fields[2]),sid=int(fields[3]),
            state=fields[0],boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    except (OSError,ValueError,IndexError,StopIteration):return None


def group_members(record):
    result=[]
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal():continue
        info=process_identity(int(path.name))
        if info and info['pgid']==record['pgid'] and info['sid']==record['pid']:
            result.append(info)
    return result


def cleanup_group(record, *, grace_seconds=.5):
    """Signal only a separately created, fingerprint-bound Agent process group."""
    current=process_identity(record['pid'])
    if record.get('pgid')!=record['pid'] or record.get('sid')!=record['pid']:
        return dict(state='identity_mismatch',signals=[])
    if current is None:return dict(state='identity_unverified',signals=[])
    if current and any(current[key]!=record.get(key) for key in ('pid','proc_start_ticks','boot_id','pgid','sid')):
        return dict(state='identity_mismatch',signals=[])
    members=group_members(record)
    if any(info['boot_id']!=record['boot_id'] or info['proc_start_ticks']<record['proc_start_ticks'] for info in members):
        return dict(state='identity_mismatch',signals=[])
    if not any(info['state']!='Z' for info in members):return dict(state='closed',signals=[])
    signals=[]
    anchor=process_identity(record['pid'])
    if anchor is None or any(anchor[key]!=record.get(key) for key in ('pid','proc_start_ticks','boot_id','pgid','sid')):
        return dict(state='identity_unverified',signals=signals)
    try:os.killpg(record['pgid'],signal.SIGTERM);signals.append('TERM')
    except ProcessLookupError:return dict(state='closed',signals=signals)
    deadline=time.monotonic()+grace_seconds
    while time.monotonic()<deadline:
        members=group_members(record)
        if not any(info['state']!='Z' for info in members):return dict(state='closed',signals=signals)
        time.sleep(.02)
    # At least one still-live original-session member anchors the group identity.
    members=group_members(record)
    if any(info['state']!='Z' for info in members):
        anchor=process_identity(record['pid'])
        if anchor is None or any(anchor[key]!=record.get(key) for key in ('pid','proc_start_ticks','boot_id','pgid','sid')):
            return dict(state='identity_unverified',signals=signals)
        try:os.killpg(record['pgid'],signal.SIGKILL);signals.append('KILL')
        except ProcessLookupError:pass
    deadline=time.monotonic()+1
    while time.monotonic()<deadline:
        if not any(info['state']!='Z' for info in group_members(record)):return dict(state='closed',signals=signals)
        time.sleep(.02)
    return dict(state='unknown',signals=signals)


def wait_without_reaping(process,seconds):
    """Keep the session leader (including a zombie) as a non-reusable identity anchor."""
    deadline=time.monotonic()+seconds
    while True:
        observed=os.waitid(os.P_PID,process.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
        if observed is not None:return observed
        if time.monotonic()>=deadline:raise subprocess.TimeoutExpired(process.args,seconds)
        time.sleep(.02)


class ParallelHostedExecutor(LinuxHostedExecutor):
    def __init__(self,*args,test_timeout_seconds=None,**kwargs):
        super().__init__(*args,**kwargs)
        c.need(test_timeout_seconds is None or (self.simulation and 0<test_timeout_seconds<=1200),
               'parallel_test_timeout_not_production')
        self.process_timeout=1200 if test_timeout_seconds is None else test_timeout_seconds

    def observe(self,request,workspace):
        folder=workspace/'output'
        cleanup=folder/'process-cleanup-v1.json'
        if cleanup.is_file() and c.read(c.plain(cleanup)).get('state')!='closed':
            return dict(state='unknown',reason='parallel_process_cleanup_not_confirmed',task_id=request['task_id'],request_sha256=c.digest(request))
        if (folder/'process-exit.json').exists():
            if not cleanup.is_file():return dict(state='unknown',reason='parallel_process_cleanup_receipt_missing',task_id=request['task_id'],request_sha256=c.digest(request))
            saved=c.read(c.plain(cleanup))
            if saved.get('state')!='closed' or saved.get('task_id')!=request['task_id'] or saved.get('request_sha256')!=c.digest(request):
                return dict(state='unknown',reason='parallel_process_cleanup_not_confirmed',task_id=request['task_id'],request_sha256=c.digest(request))
        return super().observe(request,workspace)

    def execute(self,request,workspace):
        from .hosted_round_native import verify_workspace
        self._verify_agent()
        c.check_ref(self.config['hosted_rounds']['python'],self.config['allowed_roots'])
        verify_workspace(self.config,request,workspace)
        folder=workspace/'output'
        existing=self.observe(request,workspace)
        if existing['state']!='not_started':return existing
        with self.authority.session(copy.deepcopy(request)) as session:
            c.need(session['task_id']==request['task_id'] and session['request_sha256']==c.digest(request),
                   'hosted_gateway_stage_identity_changed')
            environment=self._env(workspace,session)
            b.once(folder/'process-intent.json',dict(task_id=request['task_id'],request_sha256=c.digest(request)))
            timed_out=False
            with (folder/'console.log').open('xb') as console:
                deadline=time.monotonic()+self.process_timeout
                process=subprocess.Popen([str(self.python),'-B','-s',*self.entrypoint[1:]],cwd=self.root,env=environment,
                    stdin=subprocess.DEVNULL,stdout=console,stderr=subprocess.STDOUT,start_new_session=True)
                record=None
                try:
                    identity=process_identity(process.pid)
                    c.need(identity is not None and identity['pgid']==identity['sid']==process.pid,
                           'parallel_Agent_process_group_not_verified')
                    record=dict(schema='buildbench-hosted-process-start-v2',task_id=request['task_id'],
                        request_sha256=c.digest(request),started_at=datetime.now(timezone.utc).isoformat(),
                        agent_total_seconds=1200,agent_zip_sha256=self.config['agent']['zip']['sha256'],**identity)
                    b.once(folder/'process-start-v2.json',record)
                    try:wait_without_reaping(process,max(0,deadline-time.monotonic()))
                    except subprocess.TimeoutExpired:
                        timed_out=True;cleanup=cleanup_group(record)
                    else:cleanup=cleanup_group(record)
                    code=process.wait(timeout=3)
                    if timed_out:code=124
                except BaseException:
                    if record is not None:cleanup_group(record)
                    else:process.terminate()
                    process.wait(timeout=3)
                    raise
            b.once(folder/'process-cleanup-v1.json',dict(task_id=request['task_id'],request_sha256=c.digest(request),**cleanup))
            if cleanup['state']!='closed':
                b.once(folder/'process-command-exit-v2.json',dict(task_id=request['task_id'],request_sha256=c.digest(request),
                    exit_code=code,timed_out=timed_out,cleanup_pending=True))
                return dict(state='unknown',reason='parallel_process_cleanup_not_confirmed',task_id=request['task_id'],request_sha256=c.digest(request))
            b.once(folder/'process-exit.json',dict(task_id=request['task_id'],request_sha256=c.digest(request),
                exit_code=code,timed_out=timed_out))
        return self.observe(request,workspace)
