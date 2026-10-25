"""T5 real seam regressions, synthetic material only."""
import json,os,pathlib,subprocess,sys,tempfile,unittest
import dataclasses,hashlib,threading,time
from unittest.mock import patch
from tools.evident_eval import official

class InheritedSuiteChannel(unittest.TestCase):
    def test_fix1_inherited_hello_uses_activity_deadline_and_stops_partial_read(self):
        from tools.evident_eval.outcome_bridge import Receiver
        for partial in (False,True):
            receiver,child=Receiver.inherited({'build_id':'deadline'},activity_deadline=time.monotonic()+.2)
            try:
                if partial:child.sendall(b'\x00\x00')
                receiver.thread.join(1)
                self.assertFalse(receiver.thread.is_alive())
                self.assertIn('TimeoutError:bridge_read_deadline',receiver.errors)
                self.assertIsNone(receiver.fact)
            finally:child.close();receiver.close()

    def test_fix1_delayed_phase_keeps_actual_wait_and_terminal(self):
        from tools.evident_eval.outcome_bridge import Receiver
        from tools.evident_eval.official_suite import phase
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);entry=pathlib.Path(sys.executable).resolve()
            identity=dict(case_id='synthetic',build_id='delayed',round=1,origin='candidate',candidate_hash='candidate',
                environment='synthetic',image='synthetic',build_entry={'path':str(entry),'sha256':hashlib.sha256(entry.read_bytes()).hexdigest()})
            events=root/'phase.json';receiver,child=Receiver.inherited(identity,events);live=[];stop=threading.Event()
            def watch():
                while not stop.wait(.03):
                    try:event=json.loads(events.read_text())
                    except (OSError,ValueError):continue
                    if event.get('target_wait_seconds',0)>0:live.append(event);return
            watcher=threading.Thread(target=watch);watcher.start()
            script='''import json,os,pathlib,time,sys,threading
from tools.evident_eval.outcome_bridge import Sender
from tools.evident_eval.build_evidence import TargetSpec,OutcomeWriter,run_target
identity=json.loads(os.environ['EVIDENT_SUITE_OUTCOME_IDENTITY'])
time.sleep(15.4)
s=Sender(identity,inherited=True)
r,w=os.pipe2(os.O_CLOEXEC)
def progress():
 with os.fdopen(r,'rb') as stream:
  for raw in stream:
   event=json.loads(raw)
   if event.get('target_wait_seconds') is not None:s.send('progress',target_wait_seconds=event['target_wait_seconds'])
t=threading.Thread(target=progress);t.start()
i=dict(schema_version=1,case_id=identity['case_id'],build_request_id=identity['build_id'],round=1,origin='candidate',candidate_hash='candidate',environment_id='synthetic',image_digest='synthetic',entry_path=identity['build_entry']['path'],entry_sha256=identity['build_entry']['sha256'])
spec=TargetSpec(i,(i['entry_path'],'-c','import time;time.sleep(1.5);raise SystemExit(7)'),os.getcwd(),{'PATH':'/usr/bin:/bin'},time.monotonic()+5,progress_fd=w,persistence_timeout=.25)
fact=run_target(spec,OutcomeWriter(pathlib.Path('receipt.json')),lambda:False)
os.close(w);t.join(1);s.send('terminal',outcome=fact);s.close()
'''
            began=time.monotonic()
            try:
                env=receiver.environment(child,base={**os.environ,'PYTHONPATH':str(pathlib.Path(__file__).resolve().parents[3])})
                code=phase(root,[str(entry),'-B','-c',script],root,env,root/'child.log',root/'output',25)
            finally:
                stop.set();watcher.join(1);child.close();receiver.close()
            self.assertEqual(code,0,(root/'child.log').read_text())
            self.assertGreater(time.monotonic()-began,15.4)
            self.assertIsNotNone(receiver.fact,receiver.errors)
            self.assertEqual(receiver.fact['exit_code'],7)
            self.assertTrue(live,'no progress before the phase returned')
            self.assertGreater(receiver.wait_seconds,.8);self.assertLess(receiver.wait_seconds,2.)
            self.assertEqual(receiver.errors,[])

    def test_fix1_conflict_is_sticky_after_later_valid_classification(self):
        from tools.evident_eval.outcome_bridge import Receiver,Sender,diagnostic_projection
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case.result import BuildResult
        from build_case.statuses import Status
        from build_case.diagnostics import DiagnosticsState
        identity=dict(case_id='synthetic',build_id='conflict',origin='candidate',candidate_hash='c',environment='e',target='aarch64')
        result=BuildResult('1.0','synthetic',Status.FAILED,'original',7,1,False,'aarch64',False,False,())
        state=DiagnosticsState('synthetic',package_type='rpm',target_arch='aarch64',launched=True)
        state.inspect_log('rpmbuild synthetic\nerror: deliberate failure\n');state.finish(result.status,build_exit_code=7)
        value={'result':result.to_dict(),'diagnostics':diagnostic_projection(state.to_dict(result.status))}
        receiver=Receiver(identity)
        try:
            with patch.dict(os.environ,EVIDENT_OUTCOME_SOCKET=str(receiver.path),EVIDENT_OUTCOME_TOKEN=receiver.token):sender=Sender(identity)
            self.assertTrue(sender.send('official_result',value=value))
            self.assertTrue(sender.send('official_conflict'))
            self.assertTrue(sender.send('official_result',value=value))
            sender.close();receiver.close()
            self.assertTrue(receiver.classification_conflict)
            self.assertIsNone(receiver.official_result)
        finally:
            if receiver.thread.is_alive():receiver.close()

    def test_fix1_official_forwards_receipt_conflict_before_upstream_close(self):
        from tools.evident_eval.outcome_bridge import Receiver,Sender,diagnostic_projection
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case.result import BuildResult
        from build_case.statuses import Status
        from build_case.diagnostics import DiagnosticsState
        identity=dict(case_id='synthetic',build_id='receipt-conflict',origin='candidate',candidate_hash='c',environment='e',target='aarch64')
        result=BuildResult('1.0','synthetic',Status.FAILED,'original',7,1,False,'aarch64',False,False,())
        state=DiagnosticsState('synthetic',package_type='rpm',target_arch='aarch64',launched=True)
        state.inspect_log('rpmbuild synthetic\nerror: deliberate failure\n');state.finish(result.status,build_exit_code=7)
        diagnostics=state.to_dict(result.status);value={'result':result.to_dict(),'diagnostics':diagnostic_projection(diagnostics)}
        for failed_sink in (False,True):
            with self.subTest(failed_sink=failed_sink),tempfile.TemporaryDirectory() as tmp:
                root=pathlib.Path(tmp);receiver,child=Receiver.inherited(identity);original_save=official.save;seen=[]
                env=receiver.environment(child);env['EVIDENT_SUITE_OUTCOME_FD']=str(os.dup(child.fileno()))
                def run(command,environment,log,timeout,**kwargs):
                    bridge=kwargs['bridge']
                    with patch.dict(os.environ,EVIDENT_OUTCOME_SOCKET=str(bridge.path),EVIDENT_OUTCOME_TOKEN=bridge.token):sender=Sender(identity)
                    sender.send('official_result',value=value);sender.close()
                    end=time.monotonic()+2
                    while receiver.official_result is None and time.monotonic()<end:time.sleep(.01)
                    seen.append(receiver.official_result)
                    official.save(root/'output/official-output/build-result.json',{**result.to_dict(),'message':'contradictory receipt'})
                    official.save(root/'output/official-output/build-diagnostics.json',diagnostics)
                    return {'exit_code':1,'timed_out':False}
                def save(path,value):
                    if failed_sink and pathlib.Path(path).name=='feedback.json':raise OSError('synthetic feedback sink')
                    return original_save(path,value)
                profile=dict(case_id='synthetic',case_dir=str(root),bundle_root=str(root),material_sha256={},failure_capture={'enabled':True},architecture='aarch64')
                try:
                    with patch.dict(os.environ,env),patch.object(official,'verify_profile',return_value={'build':{'timeout_seconds':10}}),patch.object(official,'preflight'),patch.object(official,'execution_environment',return_value={}),patch.object(official,'capture_environment',return_value={'EVIDENT_CAPTURE_IDENTITY':json.dumps(identity)}),patch.object(official,'run_logged',side_effect=run),patch.object(official,'save',side_effect=save):
                        if failed_sink:
                            with self.assertRaisesRegex(OSError,'synthetic feedback sink'):official.validate(profile,root/'output')
                        else:
                            feedback=official.validate(profile,root/'output')
                            self.assertEqual(feedback['status'],'environment_error')
                            self.assertEqual(feedback['official_classification'],'unknown')
                            self.assertTrue(feedback['official_classification_conflict'])
                    receiver.close()
                    self.assertEqual(seen,[value],'classification must arrive before conflicting receipt')
                    self.assertTrue(receiver.classification_conflict)
                    self.assertIsNone(receiver.official_result)
                finally:
                    child.close()
                    if receiver.thread.is_alive():receiver.close()


    def test_diagnostic_cleanup_client_does_not_inherit_model_environment(self):
        from tools.evident_eval import isolated_templates
        actual_run=subprocess.run;observed=[]
        def cleanup_probe(command,**kwargs):
            code='import os,json;print(json.dumps({k:k in os.environ for k in ("UNRELATED_CANARY_CREDENTIAL","BB_MODEL_TOKEN_FILE")}))'
            child=actual_run([sys.executable,'-B','-c',code],env=kwargs.get('env'),capture_output=True,check=True)
            observed.append(json.loads(child.stdout));return subprocess.CompletedProcess(command,0,b'',b'')
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,UNRELATED_CANARY_CREDENTIAL='synthetic',BB_MODEL_TOKEN_FILE='/synthetic/key-reference'):
            with patch.object(isolated_templates,'run_bounded',return_value={}),patch.object(isolated_templates.subprocess,'run',side_effect=cleanup_probe):
                isolated_templates.run_isolated_tree(['/bin/true'],tmp,{},image='sha256:'+'a'*64)
        self.assertEqual(observed,[{'UNRELATED_CANARY_CREDENTIAL':False,'BB_MODEL_TOKEN_FILE':False}])

    def test_actual_phase_child_fact_survives_missing_feedback_file(self):
        from tools.evident_eval.outcome_bridge import Receiver
        from tools.evident_eval.official_suite import phase
        import socket
        self.assertTrue(hasattr(Receiver,'inherited'),'suite has no independent inherited result channel')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);entry=pathlib.Path(sys.executable).resolve()
            identity=dict(case_id='synthetic',build_id='t5',round=1,origin='candidate',candidate_hash='candidate',
                environment='synthetic',image='synthetic',build_entry={'path':str(entry),'sha256':hashlib.sha256(entry.read_bytes()).hexdigest()})
            receiver,child=Receiver.inherited(identity)
            script='''import json,os,pathlib,time,sys
from tools.evident_eval.outcome_bridge import Sender
from tools.evident_eval.build_evidence import TargetSpec,OutcomeWriter,run_target
identity=json.loads(os.environ['EVIDENT_SUITE_OUTCOME_IDENTITY'])
s=Sender(identity,inherited=True)
i=dict(schema_version=1,case_id=identity['case_id'],build_request_id=identity['build_id'],round=1,origin='candidate',candidate_hash='candidate',environment_id='synthetic',image_digest='synthetic',entry_path=identity['build_entry']['path'],entry_sha256=identity['build_entry']['sha256'])
spec=TargetSpec(i,(i['entry_path'],'-c','raise SystemExit(7)'),os.getcwd(),{'PATH':'/usr/bin:/bin'},time.monotonic()+5)
fact=run_target(spec,OutcomeWriter(pathlib.Path('receipt.json')),lambda:False)
s.send('terminal',outcome=fact);s.close()
raise OSError('synthetic final feedback persistence failure')
'''
            try:
                env=receiver.environment(child,base={**os.environ,'PYTHONPATH':str(pathlib.Path(__file__).resolve().parents[3])})
                code=phase(root,[str(entry),'-B','-c',script],root,env,root/'child.log',root/'output',10)
            finally:child.close();receiver.close()
            self.assertNotEqual(code,0)
            self.assertFalse((root/'output/feedback.json').exists())
            self.assertEqual(receiver.fact['exit_code'],7)
            self.assertTrue(receiver.fact['result_known'])
            self.assertEqual(receiver.errors,[])

    def test_oversized_view_receipt_is_explicit_unknown(self):
        from tools.evident_eval import log_view
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(log_view,'_read',return_value={'status':'complete','path':'x'*6000}):
                result=log_view.sample(pathlib.Path(tmp)/'source',pathlib.Path(tmp)/'view')
            self.assertEqual(result['status'],'unknown')
            self.assertEqual(result['reason'],'view_receipt_limit')

    def test_actual_phase_cancel_and_no_fact_remain_unknown(self):
        from tools.evident_eval.outcome_bridge import Receiver,phase_fds
        from tools.evident_eval.official_suite import phase
        identity=dict(case_id='synthetic',build_id='b',origin='candidate',candidate_hash='c',environment='e')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            for script,limit in [('pass',3),('import time;time.sleep(30)',.2)]:
                receiver,child=Receiver.inherited(identity);began=time.monotonic()
                try:
                    env=receiver.environment(child,base=os.environ)
                    with self.assertRaisesRegex(ValueError,'unowned_suite_outcome_fd'):phase_fds(dict(env))
                    try:phase(root,[sys.executable,'-B','-c',script],root,env,root/'child.log',root/'output',limit)
                    except TimeoutError:self.assertEqual(limit,.2)
                finally:child.close();receiver.close()
                self.assertIsNone(receiver.fact);self.assertIsNone(receiver.official_result)
                self.assertLess(time.monotonic()-began,3)

    def test_original_cli_classification_survives_original_receipt_write_failure(self):
        from tools.evident_eval.outcome_bridge import Receiver
        from tools.evident_eval.layered_official import install_official_hooks
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case import cli
        from build_case.result import BuildResult
        from build_case.statuses import Status
        from build_case.diagnostics import DiagnosticsState
        identity=dict(case_id='synthetic',build_id='b',origin='candidate',candidate_hash='c',environment='e',target='aarch64')
        with tempfile.TemporaryDirectory() as tmp:
            receiver=Receiver(identity)
            original=(cli.run_build,cli._evaluate_workspace,cli._write_result_safely)
            try:
                with patch.dict(os.environ,EVIDENT_OUTCOME_SOCKET=str(receiver.path),EVIDENT_OUTCOME_TOKEN=receiver.token):
                    cap=install_official_hooks(cli,identity,())
                result=BuildResult('1.0','synthetic',Status.FAILED,'original message',7,1,False,'aarch64',False,False,())
                state=DiagnosticsState('synthetic',package_type='rpm',target_arch='aarch64',launched=True)
                state.inspect_log('rpmbuild synthetic\nerror: deliberate failure\n');state.finish(result.status,build_exit_code=7)
                with patch.object(cli,'write_result',side_effect=OSError('receipt sink')):
                    self.assertFalse(cli._write_result_safely(pathlib.Path(tmp),result,state))
                cap.sender.close();receiver.close()
                self.assertEqual(receiver.official_result['result'],result.to_dict())
                self.assertEqual(official.result_status(receiver.official_result['result'],receiver.official_result['diagnostics'],{'case_id':'synthetic','architecture':'aarch64'}),'build_failed')
                self.assertFalse((pathlib.Path(tmp)/'build-result.json').exists())
                from tools.evident_eval.outcome_bridge import validate_official
                wrong=json.loads(json.dumps(receiver.official_result));wrong['result']['timed_out']='false'
                with self.assertRaisesRegex(ValueError,'official_result_boolean'):validate_official(wrong,identity,None)
                with self.assertRaisesRegex(ValueError,'official_result_identity'):validate_official(receiver.official_result,{**identity,'target':'amd64'},None)
            finally:
                cli.run_build,cli._evaluate_workspace,cli._write_result_safely=original

    def test_optional_receipt_fifo_is_bounded(self):
        from tools.evident_eval.bounded_persistence import read_json
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/'receipt';os.mkfifo(path);start=time.monotonic()
            with self.assertRaises(ValueError):read_json(path,.2)
            self.assertLess(time.monotonic()-start,1)

class LayeredDiagnostics(unittest.TestCase):
    def test_partial_compiler_scene_keeps_role_alias_and_request_identity(self):
        from tools.evident_eval.layered_diagnostics import LayeredDiagnostics as Service
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);receipt=root/'scene.json'
            identity=dict(environment_id='e',candidate_hash='c',build_request_id='b')
            receipt.write_text(json.dumps(dict(schema_version='failure-scene-v4',scene_id='s',failure_id='f',
                identity=identity,command_ref='cmd',snapshot_complete=True,replay_context_complete=True,
                cache_eligible=True,materials=[],missing_context=[],failure=dict(kind='process_crash',
                    phase='compile',role='compiler',signal=11))))
            service=Service(root/'out',root/'tools','e');service.register(receipt)
            request=dict(diagnostic_request_id='diagnostic-1',scene_id='s',failure_id='f',
                expected_identity=identity,kind='test_crash',question='stack')
            first=service.request(request,900)
            self.assertEqual(first['role'],'compiler','legacy alias must not erase actual compiler role')
            self.assertEqual(first['phase'],'compile')
            self.assertEqual(first['kind'],'process_crash')
            self.assertEqual(first['status'],'unavailable');self.assertEqual(first['real_diagnostic_runs'],0)
            self.assertEqual(first,service.request(request,900))
            with self.assertRaisesRegex(ValueError,'reused_diagnostic_request_identity'):
                service.request({**request,'question':'different'},900)
            wrong=service.request({**request,'diagnostic_request_id':'diagnostic-2','expected_identity':{**identity,'candidate_hash':'other'}},900)
            self.assertEqual(wrong['reason'],'scene_identity_mismatch')
            self.assertEqual(wrong['real_diagnostic_runs'],0)

    def test_actual_backend_does_not_offer_legacy_freeze_hash_as_replay(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.tests import test_official_feedback as fixtures
        import shutil
        h=fixtures.OfficialFeedback(methodName='runTest');h.setUp();self.addCleanup(h.doCleanups)
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);fs=root/'rootfs/bin';fs.mkdir(parents=True)
            shutil.copy2('/bin/true',fs/'true')
            receipt=root/'diagnostic-scene.json'
            receipt.write_text(json.dumps(dict(schema_version=3,environment='e',complete=True,status='retained',
                target='amd64',origin='baseline',build_id='old',candidate_hash='c',
                steps=[dict(step_id='s',kind='test_crash',program='/bin/true',context_complete=True,fd_context='null')],files=[])))
            h.row['profile']['failure_capture']=dict(tools_root=str(root/'tools'))
            h.baseline['failure_scene']=str(receipt)
            backend=Backend(h.run,h.row,h.config,h.ws,h.baseline,{},lambda e:None,lambda *a:None)
            backend.identity['environment_id']='e'
            service=backend.diagnostic_service();caps=service.capabilities()
            self.assertEqual(caps['kinds'],[],'old freeze-only evidence was advertised for replay')
            self.assertIn('legacy_scene_read_only',json.dumps(caps))
            result=service.request(dict(kind='test_crash',step_id='old:s',question='stack'),900)
            self.assertEqual(result['status'],'unavailable')
            self.assertEqual(result['real_diagnostic_runs'],0)

    @staticmethod
    def target_spec(root, script, **kw):
        from tools.evident_eval.build_evidence import TargetSpec
        entry=pathlib.Path(sys.executable).resolve()
        identity=dict(schema_version=1,case_id='synthetic',build_request_id='t5',round=1,
            origin='candidate',candidate_hash='candidate',environment_id='synthetic',
            image_digest='synthetic',entry_path=str(entry),entry_sha256=hashlib.sha256(entry.read_bytes()).hexdigest())
        return TargetSpec(identity,(str(entry),'-B','-c',script),str(root),{'PATH':'/usr/bin:/bin'},time.monotonic()+5,**kw)

    def test_target_stdio_and_live_wait_are_independent_of_entry_ack(self):
        from tools.evident_eval import build_evidence as api
        self.assertIn('progress_fd',api.TargetSpec.__dataclass_fields__, 'real wait progress transport is missing')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp); read,write=os.pipe(); progress_r,progress_w=os.pipe()
            observed=[];events=[]
            def drain(fd,out):
                with os.fdopen(fd,'rb') as stream:out.append(stream.read())
            logthread=threading.Thread(target=drain,args=(read,observed));logthread.start()
            eventthread=threading.Thread(target=drain,args=(progress_r,events));eventthread.start()
            try:
                spec=self.target_spec(root,'import time;print("target bytes",flush=True);time.sleep(.8);raise SystemExit(7)',
                    stdout=write,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                    progress_fd=progress_w,persistence_timeout=.15)
                fact=api.run_target(spec,api.OutcomeWriter(root/'outcome.json'),lambda:False)
            finally:os.close(write);os.close(progress_w)
            logthread.join(2);eventthread.join(2)
            self.assertEqual(observed,[b'target bytes\n'])
            self.assertEqual(fact['exit_code'],7)
            messages=[json.loads(x) for x in events[0].splitlines()]
            waits=[x for x in messages if x['publication_kind']=='progress']
            self.assertTrue(waits,'no live verified wait progress reached host')
            self.assertTrue(all(0<x['target_wait_seconds']<.9 for x in waits))
            self.assertLess(waits[0]['received_at'],fact['terminal_received_at'])

    def test_slow_claim_fsync_is_bounded_and_never_launches(self):
        from tools.evident_eval import build_evidence as api
        self.assertIn('persistence_timeout',api.TargetSpec.__dataclass_fields__,'bounded persistence is missing')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);marker=root/'launched'
            spec=self.target_spec(root,'from pathlib import Path;Path("launched").touch()',persistence_timeout=.1)
            began=time.monotonic()
            with patch.object(api.os,'fsync',side_effect=lambda fd:time.sleep(30)):
                fact=api.run_target(spec,api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertLess(time.monotonic()-began,2)
            self.assertFalse(marker.exists())
            self.assertFalse(fact['result_known'])

    def test_regular_progress_destination_is_rejected_before_target_launch(self):
        from tools.evident_eval import build_evidence as api
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            with (root/'not-a-pipe').open('wb') as output:
                spec=self.target_spec(root,'from pathlib import Path;Path("launched").touch()',progress_fd=output.fileno())
                fact=api.run_target(spec,api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertFalse((root/'launched').exists(),'regular progress I/O can block result receiver')
            self.assertFalse(fact['result_known'])

    def test_slow_terminal_host_fsync_does_not_erase_trusted_result(self):
        from tools.evident_eval import build_evidence as api
        self.assertIn('persistence_timeout',api.TargetSpec.__dataclass_fields__,'bounded persistence is missing')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            spec=self.target_spec(root,'import time;time.sleep(.3);raise SystemExit(7)',persistence_timeout=.25)
            original=api._persist_host;injected=[]
            def slow(writer,state):
                if state.get('result_known'):
                    injected.append(True)
                    with patch.object(api.os,'fsync',side_effect=lambda fd:time.sleep(30)):return original(writer,state)
                return original(writer,state)
            began=time.monotonic()
            with patch.object(api,'_persist_host',slow):fact=api.run_target(spec,api.OutcomeWriter(root/'outcome.json'),lambda:False)
            self.assertLess(time.monotonic()-began,3)
            self.assertTrue(fact['outcome_received_by_host'],fact)
            self.assertEqual(fact['exit_code'],7)
            self.assertTrue(injected,'slow terminal fsync was not exercised')

    def test_driver_environment_is_allowlist_and_closes_inherited_fds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            with patch.dict(os.environ,{'UNRELATED_CANARY_CREDENTIAL':'secret-canary-only',
                    'NOVACODE_API_KEY':'synthetic-canary','EVIDENT_CAPTURE_IDENTITY':'injected',
                    'EVIDENT_OFFICIAL_CPUS':'2','PATH':'/usr/bin:/bin'}), patch.object(official.shutil,'which',return_value='/usr/bin/docker'):
                env=official.execution_environment(dict(docker_host=official.SOCKET),root)
            with (root/'private').open('wb') as stream:
                os.set_inheritable(stream.fileno(),True)
                code='import os,json; print(json.dumps(dict(keys=sorted(os.environ),fd_exists=os.path.exists("/proc/self/fd/%d"))))'%stream.fileno()
                child=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,check=True)
            observed=json.loads(child.stdout)
            self.assertNotIn('UNRELATED_CANARY_CREDENTIAL',observed['keys'])
            self.assertNotIn('NOVACODE_API_KEY',observed['keys'])
            self.assertNotIn('EVIDENT_CAPTURE_IDENTITY',observed['keys'])
            self.assertFalse(observed['fd_exists'])
            self.assertEqual(env['EVIDENT_OFFICIAL_CPUS'],'2')

class OfficialLayeredSeam(unittest.TestCase):
    def test_actual_official_callable_preserves_argv_log_and_target_result_when_observer_fails(self):
        import importlib.util
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.layered_official'),'explicit official run_build seam is missing')
        from tools.evident_eval.layered_official import install_official_hooks
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime'
        sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case import cli,runner
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        from types import SimpleNamespace
        original=cli.run_build;evaluate=cli._evaluate_workspace;popen=subprocess.Popen
        self.addCleanup(setattr,cli,'run_build',original);self.addCleanup(setattr,cli,'_evaluate_workspace',evaluate)
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);work=root/'work';work.mkdir();out=root/'out';out.mkdir()
            recipe=work/'synthetic.spec';recipe.write_text('# synthetic')
            build=root/'build';build.write_text('#!/bin/sh\nwhile [ "$1" != "--logfile" ]; do shift; done\nshift\nrm -f "$1"\nprintf "payload\\377\\nBB_FINISHED\\n" > "$1"\nexit 7\n');build.chmod(0o755)
            case=SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(recipe,work/'config',(), 'amd64',5,1,'chroot'))
            identity=dict(build_id='request',candidate_hash='c',environment='e',origin='baseline',
                build_entry=dict(path=str(build),sha256=hashlib.sha256(build.read_bytes()).hexdigest()))
            install_official_hooks(cli,identity,['/missing/observer'])
            log=out/'build.log';log.write_bytes(b'prefix discarded\n')
            result=cli.run_build(case,work,Workspace(work,root/'build-root'),log,build)
            self.assertIs(subprocess.Popen,popen,'the official adapter replaced global Popen')
            self.assertEqual(result.exit_code,7,'observer failure erased independent target wait')
            self.assertEqual(result.command,runner.build_command(case,work,Workspace(work,root/'build-root'),log,build))
            self.assertEqual(log.read_bytes(),b'payload\xff\nBB_FINISHED\n')
            receipt=json.loads((out/'target-outcome.json').read_text())['payload']
            self.assertTrue(receipt['result_known']);self.assertEqual(receipt['exit_code'],7)

    def test_readonly_view_records_final_generation_and_does_not_truncate_source(self):
        from tools.evident_eval.log_view import sample
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);log=root/'build.log';log.write_bytes(b'prefix')
            first=sample(log,root/'early-view',final=False)
            log.unlink();data=b'x\n'*100000+b'\xff\nTAIL_ERROR\nOFFICIAL_FOOTER\n';log.write_bytes(data)
            final=sample(log,root/'final-view',final=True)
            self.assertFalse(first['source_final']);self.assertTrue(final['source_final'])
            self.assertEqual(final['source_sha256'],hashlib.sha256(data).hexdigest())
            self.assertEqual(log.read_bytes(),data);self.assertTrue(final['view_truncated'])
            self.assertLess(final['view_bytes'],256*1024)
            self.assertNotEqual((first['source_inode'],first['source_ctime_ns'],first['source_bytes']),(final['source_inode'],final['source_ctime_ns'],final['source_bytes']))
            self.assertIn('TAIL_ERROR',(root/'final-view').read_text())
            failed=sample(log,root/'absent'/'bad'/'view',seconds=0)
            self.assertEqual(failed['status'],'unknown');self.assertEqual(log.read_bytes(),data)

    def test_live_wait_and_terminal_cross_independent_launcher_channel(self):
        from tools.evident_eval.outcome_bridge import Receiver
        from tools.evident_eval.layered_official import Capture
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);(root/'x.spec').write_text('# synthetic')
            build=root/'build';build.write_text('#!/bin/sh\nsleep .8\nexit 7\n');build.chmod(0o755)
            identity=dict(build_id='bridge',case_id='synthetic',candidate_hash='c',environment='e',origin='candidate',build_entry=dict(path=str(build),sha256=hashlib.sha256(build.read_bytes()).hexdigest()))
            phase=root/'phase.json';receiver=Receiver(identity,phase,dict(validation_id='v',case_id='synthetic',round=1,candidate_hash='c'))
            self.addCleanup(receiver.close)
            with patch.dict(os.environ,{'EVIDENT_OUTCOME_SOCKET':str(receiver.path),'EVIDENT_OUTCOME_TOKEN':receiver.token}):capture=Capture(identity,[])
            case=SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(root/'x.spec',root/'conf',(),'amd64',5,1,'chroot'))
            outcome=capture.run_build(case,root,Workspace(root,root/'build-root'),root/'build.log',build)
            capture.sender.close();receiver.thread.join(1)
            self.assertEqual(outcome.exit_code,7);self.assertIsNotNone(receiver.fact)
            self.assertEqual(receiver.fact['exit_code'],7);self.assertTrue(receiver.fact['outcome_received_by_host'])
            self.assertGreater(receiver.wait_seconds,.5);self.assertLess(receiver.wait_seconds,1.)
            event=json.loads(phase.read_text());self.assertEqual(event['clock'],'target-wait-v1')
            self.assertAlmostEqual(event['target_wait_seconds'],receiver.wait_seconds)

class BridgeFailures(unittest.TestCase):
    def test_partial_frame_close_is_bounded(self):
        import socket
        from tools.evident_eval.outcome_bridge import Receiver
        receiver=Receiver(dict(build_id='b'));peer=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        try:
            peer.connect(str(receiver.path));peer.sendall(b'\x00\x00')
            time.sleep(.05);started=time.monotonic();receiver.close()
            self.assertLess(time.monotonic()-started,1.2)
            self.assertFalse(receiver.thread.is_alive())
            self.assertIsNone(receiver.fact)
        finally:peer.close()

    def test_incomplete_and_forged_bound_facts_are_rejected(self):
        from tools.evident_eval.outcome_bridge import Receiver,Sender
        identity=dict(build_id='bridge-negative',case_id='synthetic',candidate_hash='c',environment='e',round=2,
            image='synthetic',origin='candidate')
        for update in ({'result_known':'true'}, {'result_known':True}, {'result_known':False}):
            with self.subTest(update=update):
                receiver=Receiver(identity)
                try:
                    with patch.dict(os.environ,{'EVIDENT_OUTCOME_SOCKET':str(receiver.path),'EVIDENT_OUTCOME_TOKEN':receiver.token}):sender=Sender(identity)
                    sender.send('terminal',outcome=dict(identity={'build_request_id':identity['build_id']},outcome_received_by_host=True,**update))
                    sender.close();receiver.thread.join(.6)
                    self.assertIsNone(receiver.fact,'unvalidated bridge payload became trusted fact')
                    self.assertTrue(receiver.errors)
                finally:receiver.close()
class RegisteredReplay(unittest.TestCase):
    def test_real_v4_saved_scenes_execute_once_and_reject_modified_copies(self):
        import shutil
        from tools.evident_eval.layered_diagnostics import LayeredDiagnostics as Service
        from tools.evident_eval.version_proof import load_trusted_contracts
        pins=pathlib.Path(__file__).parent/'fixtures/scene_version_pins.json'
        registry=load_trusted_contracts(pins,hashlib.sha256(pins.read_bytes()).hexdigest())
        fixtures=pathlib.Path('/opt/buildbench-official10/offline-checks/layered-t4-real-chains-fix1')
        tools=pathlib.Path('/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2')
        with tempfile.TemporaryDirectory(prefix='t5-replay-') as tmp,patch.dict(os.environ,{
            'EVIDENT_DIAGNOSTIC_IMAGE':'sha256:184acd8f5618cef4f6ea0c50a2de3e26c07c4a22ebb031a2b8cc6abeb7a2cde4','DOCKER_HOST':official.SOCKET}):
            root=pathlib.Path(tmp)
            for mode,kind in (('static-crash','crash_stack'),('link-rsp','link_inputs')):
                with self.subTest(mode=mode):
                    source=fixtures/mode/'retained';retained=root/mode/'retained';shutil.copytree(source,retained)
                    receipt=retained/'receipt.json';meta=json.loads(receipt.read_text())
                    for material in meta['materials']:
                        material['fixed_copy']=str(retained/pathlib.Path(material['fixed_copy']).relative_to('/retained'))
                    meta['scene_root']=str(retained/meta['scene_id'])
                    meta['identity']['environment_id']='t5-offline-fixture'
                    meta['failure']={'phase':'compile' if mode=='static-crash' else 'link','role':'compiler' if mode=='static-crash' else 'linker','signal':11 if mode=='static-crash' else None}
                    receipt.write_text(json.dumps(meta))
                    service=Service(root/mode/'diagnostics',tools,'t5-offline-fixture',contracts={meta['command_ref']:registry.select(mode)},
                        diagnostic_image='sha256:184acd8f5618cef4f6ea0c50a2de3e26c07c4a22ebb031a2b8cc6abeb7a2cde4')
                    service.register(receipt)
                    self.assertEqual(service.capabilities()['status'],'available','registered v4 consumer is missing')
                    request=dict(diagnostic_request_id='first',scene_id=meta['scene_id'],failure_id=meta['failure_id'],expected_identity=meta['identity'],kind=kind)
                    result=service.request(request,900)
                    self.assertEqual(result['status'],'observed',str(result)+' RAW='+pathlib.Path(result['log_path']).read_text())
                    self.assertEqual(result['reproduction_status'],'reproduced',result)
                    self.assertEqual(result['real_diagnostic_runs'],1,result)
                    if os.environ.get('EVIDENT_ACCEPTANCE_DIR'):
                        evidence=pathlib.Path(os.environ['EVIDENT_ACCEPTANCE_DIR'])/mode;evidence.mkdir(parents=True,exist_ok=True)
                        shutil.copy2(result['log_path'],evidence/'process.log');(evidence/'result.json').write_text(json.dumps(result,indent=2))
                    legacy=service.request({'diagnostic_request_id':'legacy','step_id':meta['scene_id']+':'+meta['failure_id'],'kind':kind},900)
                    self.assertTrue(legacy['cache_hit']);self.assertEqual(legacy['real_diagnostic_runs'],0)
                    self.assertEqual(result,service.request(request,900))
                    cached=service.request({**request,'diagnostic_request_id':'cached'},900)
                    self.assertTrue(cached['cache_hit']);self.assertEqual(cached['real_diagnostic_runs'],0)
                    text=pathlib.Path(result['log_path']).read_text()
                    self.assertIn('SIGSEGV' if mode=='static-crash' else 'undefined reference',text)
                    self.assertEqual(result['role'],meta['failure']['role'])
                    blob=pathlib.Path(meta['materials'][0]['fixed_copy']);blob.write_bytes(b'changed')
                    rejected=service.request({**request,'diagnostic_request_id':'changed'},900)
                    self.assertEqual(rejected['status'],'unavailable');self.assertEqual(rejected['real_diagnostic_runs'],0)
                    self.assertFalse(rejected['cache_hit'])
class PinnedCliPipeline(unittest.TestCase):
    def test_real_classifier_footer_and_freeze_precede_cleanup(self):
        import types,shutil
        from tools.evident_eval.layered_official import install_official_hooks
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime'
        sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case import cli,runner
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        evaluate=cli._evaluate_workspace;run=cli.run_build
        self.addCleanup(setattr,cli,'_evaluate_workspace',evaluate);self.addCleanup(setattr,cli,'run_build',run)
        for code in (0,7):
            with self.subTest(code=code),tempfile.TemporaryDirectory() as tmp:
                root=pathlib.Path(tmp);out=root/'out';out.mkdir();fs=root/'build-root';fs.mkdir();recipe=root/'x.spec';recipe.write_text('#synthetic')
                build=root/'builder';build.write_text('#!/bin/sh\nwhile [ "$1" != "--logfile" ]; do shift; done\nshift\nrm -f "$1"\nprintf "source line\\377\\nTAIL_ERROR\\n" > "$1"\nexit '+str(code)+'\n');build.chmod(0o755)
                manifest=types.SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(recipe,root/'conf',(),'amd64',5,1,'chroot'))
                workspace=Workspace(root,fs);invocation=types.SimpleNamespace(output_dir=out,patch_file=None,case_root=root)
                def backend(call):
                    return cli.make_obs_rpm_adapter(preflight=lambda:None,run=lambda *args:call(*args,executable=build),
                        collect=lambda *args:cli._empty_artifact_outcome('synthetic'),cleanup=lambda *args:None)
                log=out/'build.log';log.write_bytes(b'official prefix\n')
                expected=evaluate(invocation,manifest,workspace,cli._EvaluationState(),time.monotonic(),backend(runner.run_build),cli.DiagnosticsState('synthetic'))
                raw=log.read_bytes();expected_status=cli._read_log_for_status(log,backend(runner.run_build).finished_marker(manifest))
                log.write_bytes(b'official prefix\n')
                cli._evaluate_workspace=evaluate
                capture=install_official_hooks(cli,dict(build_id='pipeline-'+str(code),case_id='synthetic',candidate_hash='c',environment='e',origin='baseline',
                    build_entry={'path':str(build),'sha256':hashlib.sha256(build.read_bytes()).hexdigest()}),[])
                actual=cli._evaluate_workspace(invocation,manifest,workspace,cli._EvaluationState(),time.monotonic(),backend(cli.run_build),cli.DiagnosticsState('synthetic'))
                self.assertEqual((actual.build_exit_code,actual.status,actual.message),(expected.build_exit_code,expected.status,expected.message))
                self.assertEqual(log.read_bytes(),raw)
                self.assertEqual(cli._read_log_for_status(log,backend(cli.run_build).finished_marker(manifest)),expected_status)
                if code:
                    receipt=out/'failure-scene/diagnostic-scene.json'
                    self.assertTrue(receipt.is_file(),(out/'failure-scene-error.json').read_text() if (out/'failure-scene-error.json').exists() else 'no freeze receipt')
                    scene=json.loads(receipt.read_text());self.assertEqual(scene['schema_version'],'failure-scene-v4');self.assertFalse(scene['replay_context_complete'])
                    shutil.rmtree(fs);self.assertTrue(receipt.exists())
                self.assertEqual(capture.outcome['exit_code'],code)
class ObservationPreparation(unittest.TestCase):
    def test_parser_start_failure_does_not_gate_single_target(self):
        from tools.evident_eval.layered_official import Capture
        from tools.evident_eval.trace_capture import TraceSession
        import types
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);recipe=root/'x.spec';recipe.write_text('# synthetic')
            marker=root/'starts';build=root/'build';build.write_text('#!/bin/sh\necho started >> '+str(marker)+'\nexit 7\n');build.chmod(0o755)
            identity=dict(build_id='prepare',case_id='synthetic',candidate_hash='c',environment='e',origin='baseline',build_entry={'path':str(build),'sha256':hashlib.sha256(build.read_bytes()).hexdigest()})
            capture=Capture(identity,['/bin/true'])
            case=types.SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(recipe,root/'conf',(),'amd64',5,1,'chroot'))
            with patch.object(TraceSession,'prepare',side_effect=OSError('parser startup fault')):
                result=capture.run_build(case,root,Workspace(root,root/'fs'),root/'build.log',build)
            self.assertEqual(result.exit_code,7);self.assertEqual(marker.read_text().splitlines(),['started'])
            self.assertEqual(capture.outcome['observer']['status'],'unavailable')
class NamedDiagnosticEnvironment(unittest.TestCase):
    def test_backend_passes_frozen_image_without_ambient_authorization(self):
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.tests import test_official_feedback as fixtures
        h=fixtures.OfficialFeedback(methodName='runTest');h.setUp();self.addCleanup(h.doCleanups)
        image='sha256:184acd8f5618cef4f6ea0c50a2de3e26c07c4a22ebb031a2b8cc6abeb7a2cde4'
        h.row['profile']['failure_capture']={'tools_root':'/missing/tools','diagnostic_image':image}
        with patch.dict(os.environ,{'EVIDENT_DIAGNOSTIC_IMAGE':'sha256:'+'0'*64}):
            service=Backend(h.run,h.row,h.config,h.ws,h.baseline,{},lambda e:None,lambda *a:None).diagnostic_service()
        self.assertEqual(getattr(service,'diagnostic_image',None),image)

class OfficialHeartbeat(unittest.TestCase):
    def test_pinned_heartbeat_writer_remains_separate_from_source_log(self):
        from tools.evident_eval.layered_official import Capture
        import types
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case import runner
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);(root/'x.spec').write_text('# synthetic');events=root/'build-events.jsonl';events.touch()
            script=root/'build';script.write_text('#!/bin/sh\nsleep 1.5\nexit 7\n');script.chmod(0o755)
            capture=Capture(dict(build_id='heartbeat',case_id='synthetic',candidate_hash='c',environment='e',origin='baseline',build_entry={'path':str(script),'sha256':hashlib.sha256(script.read_bytes()).hexdigest()}),[])
            case=types.SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(root/'x.spec',root/'conf',(),'amd64',5,1,'chroot'))
            with patch.object(runner,'_HEARTBEAT_INTERVAL_SECONDS',.2):result=capture.run_build(case,root,Workspace(root,root/'fs'),root/'build.log',script)
            self.assertEqual(result.exit_code,7)
            observed=[json.loads(x) for x in events.read_text().splitlines()]
            self.assertTrue(any(x['event']=='heartbeat' and x['stage']=='build' for x in observed))
            self.assertNotIn('"event":"heartbeat"',(root/'build.log').read_text())
