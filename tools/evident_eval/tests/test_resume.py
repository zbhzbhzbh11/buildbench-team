import pathlib,tempfile,unittest,json,hashlib
from tools.evident_eval.runner import require_freeze, recover_completed,stage_agent
class Resume(unittest.TestCase):
    def test_strict_finalization_rejects_stale_export_after_new_candidate_edit(self):
        from test_validator import toy_source
        from tools.evident_eval.source import export_worktree,save
        from tools.evident_eval.validator import candidate_digest
        from tools.evident_eval.runner import record_source_export
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);ws=p/'workspace';repo=ws/'work/repo';repo.mkdir(parents=True);toy_source(repo,'first')
            (ws/'input/source').mkdir(parents=True);save(ws/'input/case.json',{'package':{'name':'toy','version':'1.0'}})
            export=export_worktree(ws,p/'old-export');receipt=p/'receipt.json';save(receipt,{'source_identity':{'dsc':{'sha256':export['dsc_sha256']}}})
            (repo/'new-input').write_text('candidate changed after old feedback')
            result={'validator':'final_source_locked_local','candidate_hash':candidate_digest(repo),'source_export':export,'build_receipt':str(receipt)}
            with self.assertRaisesRegex(ValueError,'validated_export_candidate_mismatch'):
                record_source_export(result,ws,p/'native','followup','toy')
            self.assertNotIn('bundle_export',result)

    def test_strict_finalization_reuses_exact_built_source_not_a_new_export(self):
        from test_validator import toy_source
        from tools.evident_eval.source import export_worktree,save
        from tools.evident_eval.validator import candidate_digest
        from tools.evident_eval.runner import record_source_export
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);ws=p/'workspace';repo=ws/'work/repo';repo.mkdir(parents=True);toy_source(repo,'fixed')
            (ws/'input/source').mkdir(parents=True);save(ws/'input/case.json',{'package':{'name':'toy','version':'1.0'}})
            export=export_worktree(ws,p/'delivery-export');receipt=p/'receipt.json'
            save(receipt,{'source_identity':{'dsc':{'sha256':export['dsc_sha256']}}})
            result={'validator':'final_source_locked_local','candidate_hash':candidate_digest(repo),'source_export':export,'build_receipt':str(receipt)}
            record_source_export(result,ws,p/'native','fixed24','toy')
            self.assertEqual(result['bundle_export']['dsc'],export['dsc'])
            self.assertFalse((p/'native/fixed24').exists())
            pathlib.Path(export['dsc']).write_text(pathlib.Path(export['dsc']).read_text()+'\n')
            with self.assertRaisesRegex(ValueError,'validated_source_changed'):
                record_source_export(result,ws,p/'native','fixed24','toy')

    def test_finish_export_records_case_level_source_package_failure(self):
        from unittest.mock import patch
        from tools.evident_eval.runner import finish_export
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);log=p/'partial-export/source-build.log'
            error=ValueError('source_command_failed:'+str(log))
            with patch('tools.evident_eval.runner.export_worktree',side_effect=error):
                result=finish_export(p/'workspace',p/'native','fixed24','case-a')
            self.assertEqual(result['status'],'failed')
            self.assertEqual(result['error'],'source_command_failed')
            self.assertEqual(result['log'],str(log))
    def test_failed_candidate_export_is_kept_and_uses_explicit_original_fallback(self):
        from unittest.mock import patch
        from tools.evident_eval.runner import record_source_export
        failure={'status':'failed','error':'source_command_failed','log':'failed.log'}
        fallback={'status':'verified','source_origin':'original','dsc':'baseline.dsc','source_files':[]}
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);result={'candidate_status':'modified'}
            with patch('tools.evident_eval.runner.finish_export',return_value=failure):
                with patch('tools.evident_eval.runner.export_original_source',return_value=fallback) as export_original:
                    record_source_export(result,p/'workspace',p/'native','fixed24','case-a')
            self.assertEqual(result['source_export'],failure)
            self.assertEqual(result['source_validation'],'failed')
            self.assertEqual(result['bundle_export'],fallback)
            self.assertEqual(result['bundle_source_origin'],'original_fallback')
            export_original.assert_called_once()
    def test_followup_run_can_continue_the_existing_budget_ledger(self):
        from tools.evident_eval.runner import budget_ledger_path
        with tempfile.TemporaryDirectory() as t:
            run=pathlib.Path(t)/'new-run';shared=pathlib.Path(t)/'original-run/model-ledger.json'
            self.assertEqual(budget_ledger_path(run,{}),run/'model-ledger.json')
            self.assertEqual(budget_ledger_path(run,{'ledger_path':str(shared)}),shared)
    def test_frozen_run_cannot_switch_to_a_fresh_budget_ledger(self):
        from tools.evident_eval.runner import require_freeze
        with tempfile.TemporaryDirectory() as t:
            package=pathlib.Path(t)/'package';package.write_bytes(b'a')
            config={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'a').hexdigest(),
                    'case_ids':['a'],'mode':'development','max_tool_rounds_per_attempt':30,'max_output_tokens':16000,
                    'timeout_seconds':180,'transport_retries':2,'stagnation_rounds':7,'max_build_attempts':3,
                    'ledger_path':'/existing/model-ledger.json'}
            frozen={**config,'ledger_path':'/fresh/model-ledger.json'}
            with self.assertRaisesRegex(ValueError,'frozen_ledger_path_changed'):
                require_freeze(config,package,['a'],'commit',frozen)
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
