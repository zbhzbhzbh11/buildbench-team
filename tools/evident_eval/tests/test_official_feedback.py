import json,os,pathlib,shutil,sys,tempfile,time,unittest
from unittest.mock import patch
from tools.evident_eval import official_suite as suite
from tools.evident_eval.source import save,inventory

ROOT=pathlib.Path(__file__).resolve().parents[3]
AGENT=ROOT/'agents/evident-buildbench'

# Only this copied offline fixture overrides the transport factory. The actual
# controller, local entrypoint, feedback proxy and host supervision are retained.
STUB='''
def provider_from_environment(ledger,wire,environ=None):
    import pathlib,os,hashlib,json,time
    root=pathlib.Path(os.environ['BB_WORKSPACE'])
    class OfflineModel:
        def request(self,items,tools,stage,force=None):
            if os.environ.get('OFFLINE_MODE')=='hang':time.sleep(20)
            count=root/'output/offline-calls';count.write_text(str(int(count.read_text())+1) if count.exists() else '1')
            ev=json.loads(items[1]['content'])
            path=root/'output'/('context-'+str(ev['build_attempt'])+'.json')
            if not path.exists():path.write_text(json.dumps(ev))
            if os.environ.get('OFFLINE_MODE')=='second_round_reads' and ev['build_attempt']==2:
                seen=sum(x.get('type')=='function_call_output' for x in items)
                name,args=('finish',{'summary':'no new candidate'}) if force else ('get_file_content_tool',{'file_path':'reference-'+str(seen)})
                return {'status':'completed','output':[{'type':'function_call','call_id':count.read_text(),'name':name,'arguments':json.dumps(args)}]}
            if any(x.get('type')=='function_call_output' for x in items) or os.environ.get('OFFLINE_MODE')=='no_candidate':
                name,args='finish',{'summary':'unverified offline candidate'}
            else:
                text=(root/'work/repo/code').read_text()
                name,args='modify_file_tool',{'file_path':'code','new_content':str(int(text)+1)+'\\n','expected_hash':hashlib.sha256(text.encode()).hexdigest()}
            return {'status':'completed','output':[{'type':'function_call','call_id':count.read_text(),'name':name,'arguments':json.dumps(args)}]}
    return OfflineModel()
'''


class OfficialFeedback(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.run=pathlib.Path(self.tmp.name);self.ws=self.run/'cases/toy-case/workspace'
        for p in ('input/source','work/repo','original-source','output'):(self.ws/p).mkdir(parents=True)
        save(self.ws/'input/case.json',{'case_id':'toy-case','package':{'name':'toy','version':'1'},'platform':{'source_arch':'aarch64','target_arch':'x86_64'}})
        (self.ws/'input/initial-build.log').write_text('historical failure\n')
        (self.ws/'work/repo/code').write_text('0\n');(self.ws/'original-source/code').write_text('0\n')
        shutil.copytree(AGENT/'src',self.run/'agent/src',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        with (self.run/'agent/src/provider.py').open('a') as stream:stream.write(STUB)
        log=self.run/'baseline.log';log.write_text('fresh baseline failure\n')
        self.baseline={'case_id':'toy-case','candidate_hash':None,'status':'build_failed','log_path':str(log),'artifacts':[]}
        self.row={'case_id':'toy-case','workspace':str(self.ws),'initial_tree':inventory(self.ws/'work/repo'),
                  'profile':{'case_id':'toy-case','bundle_root':'/offline'}}
        self.config={'provider':'deepseek','model':'deepseek-flash','key_file':'/offline-no-key',
                     'agent_seconds':1200,'repair_rounds':3,'cases':[self.row]}
        self.builds=[];self.marks=[];self.delay=0

    def official_phase(self,run,command,cwd,env,log,output,timeout):
        self.assertEqual(command[command.index('-m')+1],'tools.evident_eval.official')
        time.sleep(self.delay)
        ws=pathlib.Path(command[command.index('--workspace')+1]);output=pathlib.Path(output);output.mkdir(parents=True)
        self.builds.append(ws);status=self.statuses[len(self.builds)-1]
        log=output/'build.log';log.write_text('new failure '+str(len(self.builds)))
        from tools.evident_eval.source import sha
        import hashlib
        digest=hashlib.sha256(json.dumps(inventory(ws/'work/repo'),sort_keys=True).encode()).hexdigest()
        save(output/'feedback.json',{'case_id':'toy-case','candidate_hash':digest,'status':status,'log_path':str(log),
             'artifacts':[{'name':'offline-toy.deb','sha256':'fixture'}] if status=='success' else [],'official_environment':True})
        return 0 if status=='success' else 1

    def episode(self,statuses,mode='',seconds=1200):
        fn=getattr(suite,'run_feedback_episode',None)
        self.assertTrue(callable(fn),'suite must use original AutoRepairClient feedback_backend, not an outer repair loop')
        self.statuses=statuses
        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','EVIDENT_RUN_SECONDS':str(seconds),
             'EVIDENT_LEDGER':str(self.run/'shared-ledger.json'),'OFFLINE_MODE':mode}
        config={**self.config,'agent_seconds':seconds}
        with patch.object(suite.official,'verify_profile',return_value={'build':{'timeout_seconds':30}}):
            return fn(self.run,self.row,config,self.baseline,env,self.marks.append,phase_runner=self.official_phase)

    def test_one_worker_uses_original_loop_with_real_feedback_proxy_and_three_builds(self):
        result=self.episode(['build_failed','build_failed','success'])
        self.assertEqual(result['status'],'target_build_verified_pending_review',result)
        self.assertEqual(len(self.builds),3);self.assertEqual(result['agent_processes_started'],1)
        ws=pathlib.Path(result['workspace'])
        self.assertEqual((ws/'work/repo/code').read_text(),'3\n')
        self.assertEqual((self.ws/'work/repo/code').read_text(),'0\n')
        for n in (1,2,3):
            ctx=json.loads((ws/'output'/('context-'+str(n)+'.json')).read_text())
            self.assertEqual(ctx['build_attempt'],n)
            content=pathlib.Path(ctx['evidence']['feedback']['log_path']).read_text()
            self.assertEqual(content,'fresh baseline failure\n' if n==1 else 'new failure '+str(n-1))
        self.assertTrue((ws/'output/rounds/003/trajectory.json').is_file())
        self.assertEqual(result['agent']['build_attempts'],3)

    def test_official_wait_longer_than_agent_budget_does_not_kill_the_loop(self):
        self.delay=7
        result=self.episode(['build_failed','success'],seconds=6)
        self.assertEqual(result['status'],'target_build_verified_pending_review',result)

    def test_active_worker_hang_is_still_hard_stopped(self):
        started=time.monotonic();result=self.episode([],mode='hang',seconds=3)
        self.assertEqual(result['status'],'agent_failed',result)
        self.assertLess(time.monotonic()-started,7)
        self.assertEqual(self.builds,[])
        self.assertTrue((pathlib.Path(result['workspace'])/'output/runtime-error.json').is_file())

    def test_no_candidate_makes_no_official_request(self):
        result=self.episode([],mode='no_candidate')
        self.assertEqual(result['status'],'no_candidate_change',result);self.assertEqual(self.builds,[])

    def test_no_edit_in_second_round_is_classified_without_losing_first_candidate(self):
        for n in range(30):(self.ws/'work/repo'/('reference-'+str(n))).write_text('distinct reference '+str(n))
        self.row['initial_tree']=inventory(self.ws/'work/repo')
        result=self.episode(['build_failed'],mode='second_round_reads')
        self.assertEqual(result['status'],'no_candidate_change',result)
        self.assertEqual(result['agent']['stop_reason'],'tool_round_limit_no_candidate')
        self.assertEqual(result['agent']['candidate_status'],'modified')
        self.assertEqual(result['agent_processes_started'],1)
        self.assertEqual(len(self.builds),1)
        self.assertEqual(len(result['agent']['rounds']),2)
        self.assertEqual((pathlib.Path(result['workspace'])/'work/repo/code').read_text(),'1\n')

    def test_environment_error_stops_without_a_second_agent_or_build(self):
        result=self.episode(['environment_error'])
        self.assertEqual(result['status'],'environment_blocked',result);self.assertEqual(len(self.builds),1)

    def test_candidate_export_rejection_returns_through_proxy_to_next_attempt(self):
        result=self.episode(['candidate_rejected','success'])
        self.assertEqual(result['status'],'target_build_verified_pending_review',result)
        context=json.loads((pathlib.Path(result['workspace'])/'output/context-2.json').read_text())
        self.assertEqual(context['evidence']['feedback']['status'],'candidate_rejected')
        self.assertEqual(result['agent_processes_started'],1)

    def test_official_subprocess_timeout_returns_environment_feedback(self):
        import subprocess
        def expired(*args,**kwargs):raise subprocess.TimeoutExpired('offline-fixture',1)
        self.official_phase=expired
        result=self.episode([])
        self.assertEqual(result['status'],'environment_blocked',result)
        self.assertEqual(result['candidate']['reason'],'TimeoutExpired')

    def test_user_stop_during_validation_kills_only_this_worker(self):
        def stop(*args,**kwargs):
            (self.run/'STOP').write_text('user stop');raise InterruptedError('user_stop')
        self.official_phase=stop
        with self.assertRaises(InterruptedError):self.episode([])
        start=json.loads((self.ws.parent/'native-agent/started.json').read_text())
        self.assertFalse(pathlib.Path('/proc',str(start['pid'])).exists())

    def test_existing_episode_is_preserved_without_another_process(self):
        (self.ws.parent/'native-agent').mkdir()
        with self.assertRaisesRegex(ValueError,'preserve_existing_agent_episode'):self.episode([])

    def test_new_profiles_select_native_feedback_protocol_and_outer_entry_is_retired(self):
        self.assertEqual(suite.model_settings({'provider':'deepseek'}).get('repair_protocol'),'agent-feedback-v1')
        self.assertFalse(hasattr(suite,'run_repair_rounds'))
        self.assertFalse((ROOT/'tools/evident_eval/official_rounds.py').exists())

    def prepare_execute_fixture(self):
        from tools.evident_eval.source import sha
        config={**self.config,'repair_protocol':'agent-feedback-v1'}
        save(self.run/'run-config.json',config)
        save(self.run/'progress.json',[{'case_id':'toy-case','phase':'prepared'}]);save(self.run/'results.json',[])
        immutable=(self.run/'agent',self.ws/'input',self.ws/'original-source')
        files={p.relative_to(self.run).as_posix():sha(p) for tree in immutable for p in tree.rglob('*') if p.is_file()}
        files.update({'run-config.json':sha(self.run/'run-config.json'),'baseline.log':sha(self.run/'baseline.log')})
        save(self.run/'freeze.json',dict(files=files,trees={p.relative_to(self.run).as_posix():suite.exact_inventory(p) for p in immutable}))
        suite.verify_freeze(self.run)
        suite.verify_prepared_case(self.row)

    def test_execute_uses_native_feedback_entry_and_preserves_round_reports(self):
        self.prepare_execute_fixture()
        def baseline(run,command,cwd,env,log,output,timeout):
            pathlib.Path(output).mkdir(parents=True);save(pathlib.Path(output)/'feedback.json',self.baseline);return 1
        with patch.object(suite,'check_ready',return_value={'ready':True}), \
             patch.object(suite.official,'verify_profile',return_value={'build':{'timeout_seconds':30}}), \
             patch.object(suite,'phase',side_effect=baseline), \
             patch.object(suite,'run_feedback_episode',return_value={'status':'target_build_verified_pending_review','rounds':[{'round':1}], 'agent_processes_started':1}) as native:
            result=suite.execute(self.run)
        self.assertEqual(result['completed_cases'],1);native.assert_called_once()
        self.assertEqual(json.loads((self.run/'results.json').read_text())[0]['agent_processes_started'],1)

    def test_execute_rejects_frozen_or_candidate_mutation_before_any_phase(self):
        self.prepare_execute_fixture()
        mutations=((self.run/'agent/src/provider.py','frozen_tree_changed'),
                   (self.ws/'input/initial-build.log','frozen_tree_changed'),
                   (self.ws/'work/repo/code','prepared_candidate_changed'))
        for path,reason in mutations:
            with self.subTest(path=path):
                original=path.read_bytes();path.write_bytes(original+b'changed')
                try:
                    with patch.object(suite,'check_ready',return_value={'ready':True}), \
                         patch.object(suite,'phase') as phase,patch.object(suite,'run_feedback_episode') as native:
                        with self.assertRaisesRegex(ValueError,reason):suite.execute(self.run)
                    phase.assert_not_called();native.assert_not_called()
                    self.assertEqual(json.loads((self.run/'results.json').read_text()),[])
                    self.assertEqual(json.loads((self.run/'progress.json').read_text())[0]['phase'],'prepared')
                finally:path.write_bytes(original)
        added=self.run/'agent/src/unfrozen.py';added.write_text('unexpected membership')
        with patch.object(suite,'check_ready',return_value={'ready':True}),patch.object(suite,'phase') as phase, \
             patch.object(suite,'run_feedback_episode') as native:
            with self.assertRaisesRegex(ValueError,'frozen_tree_changed'):suite.execute(self.run)
        phase.assert_not_called();native.assert_not_called()

    def test_previous_outer_protocol_is_rejected_before_any_new_phase(self):
        save(self.run/'run-config.json',self.config)
        with patch.object(suite,'check_ready',return_value={'ready':True}),patch.object(suite,'phase') as phase:
            with self.assertRaisesRegex(ValueError,'retired_outer_protocol'):suite.execute(self.run)
        phase.assert_not_called()

    def test_readiness_rejects_a_legacy_zip_for_the_new_feedback_protocol(self):
        check=getattr(suite,'feedback_entry_ready',None)
        self.assertTrue(callable(check),'new feedback protocol requires a packaged local evaluation entrypoint')
        self.assertTrue(check(self.run,{'repair_protocol':'agent-feedback-v1'}))
        (self.run/'agent/src/local_eval.py').unlink()
        self.assertFalse(check(self.run,{'repair_protocol':'agent-feedback-v1'}))
        self.assertTrue(check(self.run,{}))


if __name__=='__main__':unittest.main()
