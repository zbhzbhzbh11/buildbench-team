"""Real controller/tools/accounting with scripted model and bound host feedback."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'agent'))
from src.case_loader import Workspace
from src.budget import Ledger,CaseBudget
from src.common import digest,json_bytes,AgentError
from src.providers import Provider
from src.direct_controller import specs


class DevelopmentRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        for name in ('input','work/repo/input','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'unseen-development-fixture',
            'platform':{'source_arch':'amd64','target_arch':'arm64','distribution':'ubuntu','series':'noble'}}))
        (self.root/'input/initial-build.log').write_text('value.c:1: error: first failure\n')
        self.file=self.root/'work/repo/input/value.c';self.file.write_bytes(b'int value = 1;\n')
        self.env={'target_arch':'aarch64','image':'sha256:'+'e'*64}

    def provider(self,second_change=True):
        file=self.file
        class Scripted(Provider):
            def __init__(self):
                super().__init__('https://api.deepseek.com','fixture-key','fixture',provider_id='deepseek',
                    protocol='responses',mode='native',parameters={},tool_specs=specs())
                self.calls=0;self.histories=[]
            def complete_prepared(self,body):
                self.calls+=1;self.histories.append(json.loads(body))
                turn=(self.calls-1)%3;round_number=(self.calls-1)//3
                if turn==0:action={'action':'read_file','path':'input/value.c'}
                elif turn==1 and (round_number==0 or second_change):
                    old='1' if round_number==0 else '2';new='2' if round_number==0 else '3'
                    action={'action':'apply_edits','edits':[{'kind':'edit','path':'input/value.c',
                        'old_text':'value = '+old,'new_text':'value = '+new,'reason':'Fix the observed compiler failure'}]}
                else:action={'action':'finish'}
                return self.parse({'status':'completed','usage':{'input_tokens':100,'output_tokens':20},'output':[
                    {'type':'function_call','call_id':'fixture-'+str(self.calls),'name':action.pop('action'),'arguments':json.dumps(action)}]})
        return Scripted()

    def run_session(self,*,environment_error=False,second_change=True,max_calls=20,expire_in_build=False,succeed_first=False,unbound_log=False):
        from tools.development_runner import DevelopmentRunner
        provider=self.provider(second_change);ledger=Ledger(self.root/'output/shared-money.json',max_cny=8,max_attempts=100)
        self.observed_provider=provider
        budget=CaseBudget(seconds=600,token_limit=2000000,max_calls=max_calls,state_path=self.root/'output/shared-capacity.json')
        calls=[]
        def build(candidate):
            calls.append(candidate)
            status='environment_error' if environment_error else 'succeeded' if succeed_first else 'failed' if len(calls)==1 else 'succeeded'
            log=self.root/'output'/('build-'+str(len(calls))+'.log')
            text='value.c:1: error: second failure\n' if len(calls)==1 else 'build complete\n'
            log.write_bytes(text.encode());artifacts=[]
            if status=='succeeded':
                package=self.root/'output/result.deb';package.write_bytes(b'!<arch>\nsynthetic-artifact')
                artifacts=[{'kind':'deb','path':str(package),'size':package.stat().st_size,'sha256':digest(package.read_bytes()),'target_arch':'arm64'}]
            feedback={'candidate_sha256':candidate['candidate_sha256'],'environment_sha256':digest(json_bytes(self.env)),
                'target_arch':'arm64','status':status,'exit_code':0 if status=='succeeded' else 2,
                'exit_reason':status,'log_summary':text,'log_path':str(log),'log_sha256':digest(log.read_bytes()),'artifacts':artifacts}
            if expire_in_build:
                clock=budget.clock;budget.clock=lambda:clock()+10000
            if unbound_log:feedback.pop('log_sha256')
            return feedback
        runner=DevelopmentRunner(Workspace.load(self.root,development=False),provider,ledger,budget,
            self.root/'output/development',self.env,build,max_iterations=10,
            run_options={'rag_enabled':False,'candidate_review_enabled':False})
        return runner.run(),provider,ledger,budget,calls

    def test_second_round_uses_new_log_and_history_without_resetting_budget(self):
        result,p,ledger,budget,calls=self.run_session()
        self.assertEqual(result['status'],'verified_success');self.assertEqual(self.file.read_bytes(),b'int value = 3;\n')
        self.assertEqual(len(calls),2);self.assertEqual(ledger.summary()['attempts'],6)
        self.assertEqual(budget.summary()['attempts'],6)
        second=json.dumps(p.histories[3]);self.assertIn('second failure',second);self.assertIn('value = 2',second)
        self.assertIn('previous_repairs',second)

    def test_environment_error_stops_without_more_model_requests(self):
        result,p,_,_,calls=self.run_session(environment_error=True)
        self.assertEqual(result['status'],'validation_incomplete');self.assertEqual(p.calls,3);self.assertEqual(len(calls),1)

    def test_unchanged_failed_candidate_is_not_built_again(self):
        result,p,_,_,calls=self.run_session(second_change=False)
        self.assertEqual(result['status'],'no_progress');self.assertEqual(len(calls),1)

    def test_case_http_budget_is_shared_across_repair_rounds(self):
        result,p,ledger,budget,calls=self.run_session(max_calls=4)
        self.assertEqual(result['status'],'repair_budget_exhausted');self.assertEqual(ledger.summary()['attempts'],4)
        self.assertEqual(len(calls),1)

    def test_formal_controller_rejects_development_context(self):
        from src.direct_controller import run
        with self.assertRaises(AgentError):
            run(Workspace.load(self.root,development=False),self.provider(),Ledger(self.root/'money.json'),CaseBudget(),
                self.root/'output/formal',development_context={'candidate_sha256':'a'*64})

    def test_resume_cannot_switch_to_a_fresh_money_ledger(self):
        from tools.development_runner import DevelopmentRunner
        _,p,_,budget,_=self.run_session(environment_error=True)
        with self.assertRaises(AgentError):
            DevelopmentRunner(Workspace.load(self.root,development=False),p,Ledger(self.root/'fresh-money.json',max_cny=8),budget,
                self.root/'output/development',self.env,lambda _:None,max_iterations=10,
                run_options={'rag_enabled':False,'candidate_review_enabled':False})

    def test_success_after_total_deadline_is_not_verified(self):
        result,_,_,_,_=self.run_session(expire_in_build=True,succeed_first=True)
        self.assertEqual(result['status'],'repair_budget_exhausted')
        self.assertNotEqual(result['session']['attempts'][-1]['classification'],'verified_success')

    def test_failed_log_without_hash_is_not_fed_into_next_round(self):
        with self.assertRaises(AgentError):self.run_session(unbound_log=True)
        self.assertEqual(self.observed_provider.calls,3)

    def test_model_budget_stop_still_validates_an_existing_patch_without_more_requests(self):
        result,p,ledger,_,calls=self.run_session(max_calls=2,succeed_first=True)
        self.assertEqual(result['status'],'verified_success')
        self.assertEqual(p.calls,2);self.assertEqual(len(calls),1)
        self.assertEqual(ledger.summary()['attempts'],2)

    def test_source_packaging_failure_is_bound_feedback_not_an_unhandled_exception(self):
        from tools.development_runner import FullBuildBackend,host
        from unittest.mock import patch
        backend=FullBuildBackend(Workspace.load(self.root,development=False),{},self.root/'output/backend',self.env)
        out=self.root/'output/attempt';out.mkdir()
        with patch.object(host,'source_roundtrip',side_effect=ValueError('source_repack_failed')):
            f=backend({'attempt_output':str(out),'candidate_sha256':'a'*64,'modified_paths':['input/value.c'],'remaining_seconds':10})
        self.assertEqual(f['status'],'failed');self.assertEqual(digest(Path(f['log_path']).read_bytes()),f['log_sha256'])


if __name__=='__main__':unittest.main()
