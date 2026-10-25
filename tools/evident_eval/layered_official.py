"""Explicit official runner seam. The official CLI owns its argv and raw log."""
import hashlib,json,os,select,signal,stat,subprocess,sys,threading,time
from pathlib import Path
from .build_evidence import TargetSpec,OutcomeWriter,run_target
from .child_environment import child_environment
from .bounded_persistence import publish
from .source import save

ENTRY={'path':'/usr/lib/build/build','sha256':'622cbced1f16504d749a26f9762d5607a70048b33d54ecb2263868bc770d4f59'}

def audit(path,value):
    try:publish(save,(Path(path),value),.15);return True
    except (OSError,ValueError,TimeoutError):return False


def target_identity(identity,manifest,command):
    entry=identity.get('build_entry',ENTRY);path=Path(command[0]).resolve()
    if path!=Path(entry['path']).resolve() or hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:
        raise ValueError('official_entry_identity_changed')
    return dict(schema_version=1,case_id=manifest.case_id,build_request_id=identity['build_id'],
        round=identity.get('round',1),origin=identity.get('origin','baseline'),candidate_hash=identity['candidate_hash'],
        environment_id=identity['environment'],image_digest=identity.get('image','synthetic-unregistered'),
        entry_path=str(path),entry_sha256=entry['sha256'])


class Capture:
    def __init__(self,identity,native_tools):
        from .trace_strategy import validate_mode,DEFAULT_MODE,capture_policy
        self.trace_mode=validate_mode(identity.get('trace_mode',DEFAULT_MODE))
        self.capture_policy=capture_policy(self.trace_mode)
        if 'capture_policy' in identity and identity['capture_policy']!=self.capture_policy:
            raise ValueError('capture_policy_mismatch')
        self.identity=dict(identity);self.native_tools=tuple(native_tools);self.outcome=None
        self.trace=None;self.trace_snapshot=None;self.output=None;self.requests=set();self.cancelled=False
        self.wait_seconds=0.;self.progress=None
        from .outcome_bridge import Sender
        self.sender=Sender(self.identity)

    def run_build(self,manifest,case_root,workspace,log_path,executable=Path('/usr/bin/build')):
        from build_case import runner
        started=time.monotonic();command=();session=None;tracewrite=None;progresswrite=None;reader=None
        self.output=Path(log_path).parent
        deadline=started+manifest.build.timeout_seconds
        try:
            resolved=runner._resolved(log_path);resolved.parent.mkdir(parents=True,exist_ok=True)
            command=runner.build_command(manifest,case_root,workspace,resolved,executable)
            identity=target_identity(self.identity,manifest,command)
            key=identity['build_request_id']
            if key in self.requests:raise ValueError('build_request_already_attempted')
            self.requests.add(key)
            # No initial cwd/root may be inferred across the unattached interval.
            if self.trace_mode!='off' and self.native_tools and Path(self.native_tools[0]).is_file():
                from .trace_capture import TraceSession
                from .trace_channels import DetailedTraceSink
                session=TraceSession(key,detail_sink=DetailedTraceSink(self.output/'detailed-trace'),
                    worker_policy='trusted_pre_target',parser_batch=True,
                    startup_timeout=max(.01,min(15.,deadline-time.monotonic())))
                session.state.mark_gap('attach_early_event_gap')
                try:
                    session.prepare()
                    traceread,tracewrite=os.pipe2(os.O_CLOEXEC);session.start(traceread);self.trace=session
                except Exception as error:
                    # Optional observation cannot gate the one real target launch.
                    try:session.close()
                    except Exception:pass
                    session=None
                    if tracewrite is not None:os.close(tracewrite);tracewrite=None
                    audit(self.output/'observer-unavailable.json',{'reason':type(error).__name__})
            from .trace_strategy import STRATEGY_VERSION,PARSER_PROTOCOL
            observation=dict(mode=self.trace_mode,strategy_version=STRATEGY_VERSION,
                worker_method=session.stats.get('worker_method') if session else 'disabled',
                parser_protocol=PARSER_PROTOCOL if session else 'disabled')
            progressread,progresswrite=os.pipe2(os.O_CLOEXEC)
            def receive_progress():
                data=b'';last_heartbeat=None
                with os.fdopen(progressread,'rb',buffering=0) as stream:
                    while True:
                        chunk=stream.read(4096)
                        if not chunk:break
                        data+=chunk
                        if len(data)>8192:data=b'';continue
                        while b'\n' in data:
                            raw,data=data.split(b'\n',1)
                            try:
                                event=json.loads(raw)
                                if event['identity']!=identity:continue
                                value=event.get('target_wait_seconds')
                                if type(value) in (float,int) and value>=self.wait_seconds:self.wait_seconds=value
                                self.progress=event
                                self.sender.send('progress',target_wait_seconds=self.wait_seconds)
                                if event.get('publication_kind')=='started':last_heartbeat=event.get('target_started_at')
                                if (event.get('publication_kind')=='progress' and last_heartbeat is not None and
                                    time.monotonic()-last_heartbeat>=runner._HEARTBEAT_INTERVAL_SECONDS):
                                    last_heartbeat=time.monotonic()
                                    # Reuse the pinned CLI's separate event writer. Its optional
                                    # persistence cannot stall the direct result receiver.
                                    try:publish(lambda:runner.append_event(resolved,'heartbeat',stage='build',elapsed_seconds=runner._duration_since(started)),(),.15)
                                    except (OSError,ValueError,TimeoutError):pass
                            except (ValueError,KeyError,TypeError):pass
            reader=threading.Thread(target=receive_progress,daemon=True);reader.start()
            with resolved.open('a',encoding='utf-8') as stream:
                runner._write_header(stream,manifest,command)
                environment=child_environment(runner._build_process_environment(command) or os.environ)
                spec=TargetSpec(identity,command,str(runner._resolved(workspace.root)),environment,deadline,
                    stdout=stream.fileno(),stderr=subprocess.STDOUT,progress_fd=progresswrite,persistence_timeout=.25,
                    observer_argv=self.native_tools if session else (),observer_fd=tracewrite,observer_mode=self.trace_mode)
                self.outcome=run_target(spec,OutcomeWriter(self.output/'target-outcome.json'),lambda:self.cancelled)
                self.sender.send('terminal',outcome=self.outcome)
            fact=self.outcome;known=fact.get('result_known',False)
            code=fact.get('exit_code') if known else None
            if known and fact.get('terminal_kind')=='signal':code=-fact['signal']
            return runner.RunOutcome(code,runner._duration_since(started),fact.get('control_state')=='timeout',
                None if known else 'target_exit_unobserved',command)
        except (OSError,ValueError) as error:
            fact=self.outcome or {};code=fact.get('exit_code') if fact.get('result_known') else None
            if fact.get('result_known') and fact.get('terminal_kind')=='signal':code=-fact['signal']
            return runner.RunOutcome(code,runner._duration_since(started),fact.get('control_state')=='timeout',
                'layered_build_setup:'+type(error).__name__,command)
        finally:
            if progresswrite is not None:os.close(progresswrite)
            if reader is not None:reader.join(.25)
            if tracewrite is not None:os.close(tracewrite)
            if session is not None:
                try:
                    if not session.wait(.3):session.state.mark_gap('trace_source_eof_unconfirmed')
                    session.close();self.trace_snapshot=session.snapshot()
                    audit(self.output/'failure-index.json',self.trace_snapshot)
                except Exception as error:audit(self.output/'observer-unavailable.json',{'reason':type(error).__name__})
            if self.outcome is not None:
                audit(self.output/'capture-launch.json',dict(target_outcome=self.outcome,
                    target_wait_seconds=self.wait_seconds,observer='independent_attach',trace_mode=self.trace_mode,original_argv=list(command),
                    executed_argv=list(command),early_event_gap=True,capture_policy=self.capture_policy,
                    trace_capture=locals().get('observation',{'status':'preparation_unavailable'})))

    def freeze(self,workspace):
        if not self.output or not self.outcome or not self.outcome.get('result_known') or self.outcome.get('exit_code')==0:return
        from .scene_freeze import freeze_failure_scene,WorkspaceView,RootMapping,Material,SceneBudget
        state=self.trace_snapshot or {};failures=state.get('failures',[])
        failure=failures[-1] if failures else dict(failure_id='target-failure',context_id=None,
            command_ref=None,phase='unknown',role='unknown',signal=self.outcome.get('signal'))
        # Ordinary observed descendants never receive a synthetic replay contract.
        materials=[];context=state.get('contexts',{}).get(failure.get('context_id'),{})
        if context.get('root') and failure.get('program'):
            materials=[Material(failure['program'],'program')]
        root=Path(context.get('root') or workspace.build_root)
        view=WorkspaceView((RootMapping('/',str(root)),),tuple(materials),str(self.output/'failure-scene'),
            budget=SceneBudget())
        receipt=freeze_failure_scene({**self.outcome['identity'],'capture_policy':self.capture_policy},failure,view,deadline=time.monotonic()+120,
            quota=2*1024**3,cancel=lambda:self.cancelled)
        receipt['failure']=failure
        receipt['missing_context']=sorted(set(receipt['missing_context'])|{'attach_early_event_gap'})
        receipt['replay_context_complete']=receipt['cache_eligible']=False
        audit(self.output/'failure-scene/diagnostic-scene.json',receipt)


class BackendProxy:
    """Typed fact reconciliation at the original official backend boundary."""
    def __init__(self,backend,capture):self.backend=backend;self.capture=capture
    def __getattr__(self,name):return getattr(self.backend,name)
    def run(self,*args,**kwargs):
        from .build_evidence import reconcile_build_result
        result=self.backend.run(*args,**kwargs)
        return reconcile_build_result(result,self.capture.outcome or {})


def install_official_hooks(cli,identity,native_tools):
    """Bind only the official callable before CLI constructs its backend adapters."""
    if not hasattr(cli,'run_build'):raise ValueError('explicit_official_run_build_seam_required')
    capture=Capture(identity,native_tools);original=cli._evaluate_workspace
    cli.run_build=capture.run_build
    def evaluate(invocation,manifest,workspace,*args,**kwargs):
        if len(args)>=3:args=(*args[:2],BackendProxy(args[2],capture),*args[3:])
        elif 'backend' in kwargs:kwargs['backend']=BackendProxy(kwargs['backend'],capture)
        try:return original(invocation,manifest,workspace,*args,**kwargs)
        finally:
            try:capture.freeze(workspace)
            except Exception as error:
                if capture.output:audit(capture.output/'failure-scene-error.json',{'reason':type(error).__name__})
    cli._evaluate_workspace=evaluate;cli._layered_capture=capture
    if hasattr(cli,'_write_result_safely'):
        write=cli._write_result_safely
        def write_result(output,result,diagnostics):
            from .outcome_bridge import diagnostic_projection
            capture.sender.send('official_result',value={'result':result.to_dict(),
                'diagnostics':diagnostic_projection(diagnostics.to_dict(result.status))})
            return write(output,result,diagnostics)
        cli._write_result_safely=write_result
    return capture
