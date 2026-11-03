import importlib.util
import tempfile
import unittest
from pathlib import Path
from src.common import AgentError,digest


class Feedback058Tests(unittest.TestCase):
    def session(self,path):
        self.assertIsNotNone(importlib.util.find_spec('src.development_session'),'development feedback sessions missing')
        from src.development_session import DevelopmentSession
        return DevelopmentSession(path,'fixture','e'*64,'arm64')

    def feedback(self,root,message,status='failed',candidate='a'*64):
        p=root/('build-'+str(len(list(root.glob('build-*'))))+'.log')
        p.write_text(message,encoding='utf-8')
        return {'candidate_sha256':candidate,'environment_sha256':'e'*64,'target_arch':'aarch64',
            'status':status,'exit_code':2 if status=='failed' else None,
            'exit_reason':status,'log_summary':message,'log_path':str(p),'log_sha256':digest(p.read_bytes()),'artifacts':[]}

    def test_same_failure_and_new_failure_are_bound_to_current_candidate(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);s=self.session(root/'session.json')
            first=s.record(self.feedback(root,'a.c:1: error: missing alpha\n'),'a'*64)
            self.assertEqual(first['classification'],'initial_failure')
            same=s.record(self.feedback(root,'a.c:1: error: missing alpha\n',candidate='b'*64),'b'*64)
            self.assertEqual(same['classification'],'persistent_failure')
            new=s.record(self.feedback(root,'b.c:9: error: missing beta\n',candidate='c'*64),'c'*64)
            self.assertEqual(new['classification'],'new_failure')
            self.assertEqual(len(self.session(root/'session.json').next_evidence()['attempts']),3)

    def test_stale_candidate_formal_mode_and_log_tampering_are_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);s=self.session(root/'session.json');f=self.feedback(root,'error: missing alpha\n')
            with self.assertRaises(AgentError):s.record(f,'b'*64)
            with self.assertRaises(AgentError):s.record(f,'a'*64,development=False)
            Path(f['log_path']).write_text('tampered')
            with self.assertRaises(AgentError):s.record(f,'a'*64)

    def test_timeout_does_not_become_negative_source_evidence(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);s=self.session(root/'session.json')
            r=s.record(self.feedback(root,'Tests continue ... ok\n','timeout'),'a'*64)
            self.assertEqual(r['classification'],'incomplete_validation')
            self.assertFalse(r['hypothesis_disproved'])

    def test_development_loop_uses_new_evidence_and_stops_on_environment_block(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);s=self.session(root/'session.json')
            from src.development_session import run_development_loop
            observed=[]
            def repair(evidence):
                observed.append(len(evidence['attempts']))
                return {'candidate_sha256':('a' if not evidence['attempts'] else 'b')*64}
            def build(candidate):
                return self.feedback(root,'a.c:1: error: initial\n' if candidate['candidate_sha256']=='a'*64 else 'missing build environment\n',
                    'failed' if candidate['candidate_sha256']=='a'*64 else 'environment_error',candidate['candidate_sha256'])
            result=run_development_loop(repair,build,s,max_iterations=12)
            self.assertEqual(observed,[0,1])
            self.assertEqual(result['status'],'validation_incomplete')

    def test_generation_state_separates_transport_failure_from_unmodified_completion(self):
        from src.development_session import generation_state
        report={'termination':{'kind':'transport_error'},'candidate':{'modified_paths':[]}}
        self.assertEqual(generation_state(report),'analysis_incomplete')
        report['termination']['kind']='model_finished'
        self.assertEqual(generation_state(report),'no_change_unverified')

    def test_reloaded_session_rejects_forged_success_classification(self):
        import json
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=root/'session.json';s=self.session(path)
            s.record(self.feedback(root,'a.c:1: error: missing alpha\n'),'a'*64)
            state=json.loads(path.read_text(encoding='utf-8'))
            state['attempts'][0]['classification']='verified_success'
            # Even a recomputed integrity digest cannot replace outcome validation.
            from src.common import json_bytes
            state['state_sha256']=digest(json_bytes({k:v for k,v in state.items() if k!='state_sha256'}))
            path.write_text(json.dumps(state),encoding='utf-8')
            with self.assertRaises(AgentError):self.session(path)


if __name__=='__main__':unittest.main()
