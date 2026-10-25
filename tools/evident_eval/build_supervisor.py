"""Direct wait owner with its own deadline, disconnect and entry invalidation guard."""
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import time

try:
    from .build_evidence import OutcomeChannel, OutcomeWriter, EntryGuard, process_identity, validate_identity, signal_bound_group
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_evidence import OutcomeChannel, OutcomeWriter, EntryGuard, process_identity, validate_identity, signal_bound_group


def _cleanup_target(target):
    """The target owns a separate group: kill descendants even after its leader exits."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        saved = getattr(target,'_evidence_identity',None)
        if saved is None:
            try:saved = process_identity(target.pid)
            except FileNotFoundError:break
            if saved['ppid'] != os.getpid():break
        error = signal_bound_group(target.pid,saved['start_ticks'],saved['pgrp'],saved['session'],sig)
        if error:break
        if sig == signal.SIGTERM:time.sleep(.1)
    try:return target.wait(timeout=.3)
    except subprocess.TimeoutExpired:return None



def _attach_owned(target, spec, stopped):
    """No wait/poll of target here: our unreaped direct child cannot recycle PID."""
    result={'mode':'attach','status':'unavailable','early_event_gap':True,
            'initial_cwd':'unknown','initial_root':'unknown','initial_process_tree':'partial'}
    try:from .trace_strategy import syscall_filter,STRATEGY_VERSION
    except ImportError:from trace_strategy import syscall_filter,STRATEGY_VERSION
    mode=spec.get('observer_mode','basic');selected=syscall_filter(mode)
    result.update(trace_mode=mode,strategy_version=STRATEGY_VERSION,syscall_filter=selected)
    if mode=='off':
        result['status']='observation_disabled'
        return None,result
    argv=spec.get('observer_argv')
    if not argv:return None,result
    observer=None
    try:
        saved=target._evidence_identity;current=process_identity(target.pid)
        if current['ppid']!=os.getpid() or current['start_ticks']!=saved['start_ticks']:
            raise ValueError('attach_child_identity_changed')
        if stopped() or time.monotonic()>=spec['deadline']:raise TimeoutError('attach_inactive')
        fd=spec['observer_fd']
        command=[*argv,'-f','-qq','-v','-s','4096','-e',
            'trace='+selected,
            '-o','/proc/self/fd/'+str(fd),'-p',str(target.pid)]
        observer=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,close_fds=True)
        result['observer_pid']=observer.pid
        end=min(spec['deadline'],time.monotonic()+.5)
        while time.monotonic()<end and not stopped():
            current=process_identity(target.pid)
            if current['ppid']!=os.getpid() or current['start_ticks']!=saved['start_ticks']:
                raise ValueError('attach_child_identity_changed')
            status=Path('/proc/%d/status'%target.pid).read_text()
            traced=next(int(x.split(':',1)[1]) for x in status.splitlines() if x.startswith('TracerPid:'))
            if traced==observer.pid:result['status']='attached';break
            if observer.poll() is not None:break
            time.sleep(.005)
        if result['status']!='attached':result['reason']='attach_not_confirmed'
    except (OSError,ValueError,TimeoutError,StopIteration) as error:result['reason']=type(error).__name__
    return observer,result


def _stop_observer(observer):
    if observer is None or observer.returncode is not None:return
    try:os.killpg(observer.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    try:observer.wait(timeout=.15)
    except subprocess.TimeoutExpired:
        try:os.killpg(observer.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        try:observer.wait(timeout=.15)
        except subprocess.TimeoutExpired:pass

def main():
    channel = OutcomeChannel(socket.socket(fileno=int(sys.argv[1])))
    target = guard = observer = None
    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        spec = channel.receive(time.monotonic()+.7, lambda: stopped)
        validate_identity(spec['identity'])
        persistence_timeout=spec.get('persistence_timeout')
        if persistence_timeout is not None and not .01<=persistence_timeout<=.25:
            raise ValueError('invalid_persistence_timeout')
        sys.modules[OutcomeWriter.__module__]._PERSISTENCE_TIMEOUT=persistence_timeout
        supervisor = process_identity(os.getpid())
        fact = dict(identity=spec['identity'], launch_state='not_started', target_pid=None,
            target_start_ticks=None, supervisor_pid=os.getpid(), supervisor_start_ticks=supervisor['start_ticks'],
            result_known=False, terminal_kind='unknown', exit_code=None, signal=None,
            outcome_observed_by_supervisor=False, outcome_received_by_host=False,
            receipt_persisted=False, control_state='none', observed_by='supervisor.launch_failed',
            sequence=2, publication_kind='terminal', target_started_at=None, target_ended_at=None,
            target_wait_seconds=0.0, target_wait_started_at=None)
        try:
            if stopped or time.monotonic() >= spec['deadline']:
                raise TimeoutError('inactive_before_target')
            guard = EntryGuard(spec['identity'],spec['argv'],spec['cwd'])
            if stopped or time.monotonic() >= spec['deadline']:
                raise TimeoutError('inactive_before_target')
            # Keep exact argv/env/cwd/stdio; only process-group ownership changes.
            target = subprocess.Popen(spec['argv'], cwd=spec['cwd'], close_fds=True, process_group=0)
            target_started_at = time.monotonic()
            identity = process_identity(target.pid)
            target._evidence_identity = identity
            started = {**fact, 'launch_state':'started', 'target_pid':target.pid,
                'target_start_ticks':identity['start_ticks'], 'sequence':1, 'publication_kind':'started',
                'observed_by':'supervisor.spawn', 'target_started_at':target_started_at,
                'entry_proof':guard.check()}
            try:OutcomeWriter(spec['receipt_path']).publish('started', started)
            except OSError:pass
            channel.send(started,min(spec['deadline'],time.monotonic()+.5),lambda:stopped)
            ack = channel.receive(min(spec['deadline'],time.monotonic()+2),lambda:stopped)
            if ack != {'ack':1,'accepted':True}:raise ValueError('started_not_acknowledged')
            attach_began=time.monotonic()
            observer, observer_state = _attach_owned(target,spec,lambda:stopped)
            observer_state.update(attach_started_at=attach_began,attach_finished_at=time.monotonic())
            started['observer']=observer_state
            if observer_state['status']!='attached':_stop_observer(observer);observer=None
            elapsed = 0.0
            wait_started = time.monotonic()
            last_progress=wait_started
            reason = None
            code = None
            while True:
                proof = guard.check()
                if proof['status'] != 'valid':reason = 'entry_invalidated'
                elif stopped:reason = 'cancelled'
                elif time.monotonic() >= spec['deadline']:reason = 'timeout'
                if reason is None and select.select([channel.socket],[],[],0)[0]:
                    try:
                        if not channel.socket.recv(1,socket.MSG_PEEK):reason = 'host_disconnected'
                        else:reason = 'unexpected_host_message'
                    except (OSError,ValueError):reason = 'host_disconnected'
                if reason is not None:break
                before = time.monotonic()
                try:code = target.wait(timeout=min(.02,max(.001,spec['deadline']-before)))
                except subprocess.TimeoutExpired:pass
                finally:elapsed += time.monotonic()-before
                if code is not None:break
                if spec.get('progress_enabled') and time.monotonic()-last_progress>=.2:
                    progress={key:started[key] for key in ('identity','supervisor_pid','supervisor_start_ticks','target_pid','target_start_ticks')}
                    progress.update(publication_kind='progress',target_wait_seconds=elapsed)
                    try:channel.send(progress,time.monotonic()+.01,lambda:stopped)
                    except (OSError,TimeoutError):pass
                    last_progress=time.monotonic()
            if code is None:code = _cleanup_target(target)
            # Cleanup/serialization/started ACK never enter the actual wait counter.
            ended = time.monotonic()
            proof = guard.check()
            fact = {**started,'sequence':2,'publication_kind':'terminal','target_ended_at':ended,
                'target_wait_started_at':wait_started,'target_wait_seconds':elapsed,
                'supervision_stop_reason':reason,'control_state':reason if reason in ('timeout','cancelled') else 'none',
                'entry_proof':proof}
            if code is not None and proof['status']=='valid':
                fact.update(result_known=True,terminal_kind='signal' if code<0 else 'exit',
                    exit_code=code if code>=0 else None,signal=-code if code<0 else None,
                    outcome_observed_by_supervisor=True,observed_by='supervisor.waitpid')
            else:
                fact.update(result_known=False,terminal_kind='unknown',exit_code=None,signal=None,
                    observed_by='supervisor.unobserved',outcome_observed_by_supervisor=False,
                    untrusted_wait={'returncode':code,'reason':proof.get('reason') or reason})
        except Exception as error:
            if target is not None:
                code = _cleanup_target(target)
                fact = {**started,'sequence':2,'publication_kind':'terminal','result_known':False,
                    'terminal_kind':'unknown','exit_code':None,'signal':None,
                    'observed_by':'supervisor.unobserved','target_ended_at':time.monotonic(),
                    'entry_proof':guard.check(),'launch_error':str(error)[:160],
                    'untrusted_wait':{'returncode':code,'reason':'supervision_failed'}}
            else:fact['launch_error'] = str(error)[:160]
            if time.monotonic()>=spec['deadline']:fact['control_state']='timeout'
            elif stopped:fact['control_state']='cancelled'
        writer = OutcomeWriter(spec['receipt_path'])
        try:
            receipt = writer.publish('terminal',{**fact,'receipt_persisted':True})
            fact['receipt_persisted'] = receipt['persisted']
        except Exception:fact['receipt_persisted'] = False
        try:
            channel.send(fact,time.monotonic()+.3)
            channel.receive(time.monotonic()+.3)
        except (OSError,EOFError,ValueError,TimeoutError):pass
    finally:
        _stop_observer(observer)
        channel.close()
        if target is not None:_cleanup_target(target)
        if guard is not None:guard.close()


if __name__=='__main__':
    try:main()
    except (OSError,EOFError,ValueError,TimeoutError):sys.exit(90)
