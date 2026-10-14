import pathlib,tempfile,unittest,json,hashlib
from tools.evident_eval.runner import require_freeze, recover_completed,stage_agent
class Resume(unittest.TestCase):
    def test_git_identity_uses_existing_repo_after_caller_cwd_disappears(self):
        import os,subprocess
        from unittest.mock import patch
        from tools.evident_eval.runner import git
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);base=p/'base';repo=p/'work';repo.mkdir()
            subprocess.run(['git','init',str(base)],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            (repo/'.git').write_text('gitdir: '+str(base/'.git')+'\n');dead=p/'dead';dead.mkdir();previous=os.getcwd()
            try:
                os.chdir(dead);dead.rmdir()
                with patch('tools.evident_eval.runner.REPO',repo):self.assertEqual(git('status','--porcelain'),'')
            finally:os.chdir(previous)
    def test_stage_uses_agent_version_not_protocol_schema_version(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);repo=p/'repo';agent=repo/'agents/evident-buildbench';(agent/'src').mkdir(parents=True);run=p/'run';run.mkdir()
            (run/'run-config.json').write_text(json.dumps({'frozen':False}))
            (agent/'agent.yaml').write_text('schema_version: "0.1"\nagent:\n  version: "0.1.1"\n')
            for name in ['README.md','requirements.lock']:(agent/name).write_text('x')
            with patch('tools.evident_eval.runner.REPO',repo):dest=stage_agent(run)
            self.assertEqual(dest.name,'submission-source-0.1.1')
            self.assertEqual(json.loads((run/'run-config.json').read_text())['agent_package'],'agent-0.1.1.zip')
    def test_evaluation_without_freeze_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t)/'package';p.write_bytes(b'a')
            with self.assertRaises(ValueError):require_freeze({'frozen':False},p,['a'],'commit')
    def test_replaced_package_cannot_reuse_frozen_result_identity(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t)/'package';p.write_bytes(b'a')
            c={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'b').hexdigest(),'case_ids':['a']}
            with self.assertRaises(ValueError):require_freeze(c,p,['a'],'commit')
    def test_completed_agent_recovers_without_any_model_rerun(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);(p/'output').mkdir()
            (p/'output/case-result.json').write_text(json.dumps({'case_id':'a','model_status':'completed','candidate_status':'modified'}))
            r=recover_completed(p,'a');self.assertEqual(r['model_status'],'completed')
    def test_partial_agent_workspace_never_restarted(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):recover_completed(pathlib.Path(t),'a')
