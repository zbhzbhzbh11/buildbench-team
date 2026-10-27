import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import official_suite as suite


class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_selection_is_exactly_ten_unique_cases(self):
        rows=[{'case_id':'case-'+str(i)} for i in range(10)]
        suite.check_selection(rows)
        for invalid in (rows[:9],rows+[rows[0]],[rows[0]]*10):
            with self.assertRaises(ValueError):suite.check_selection(invalid)

    def test_explicit_subset_keeps_ten_default_and_rejects_count_mismatch(self):
        rows=[{'case_id':'case-'+str(i)} for i in range(3)]
        suite.check_selection(rows,expected_cases=3)
        with self.assertRaises(ValueError):suite.check_selection(rows)
        for count in (0,True,11):
            with self.subTest(count=count),self.assertRaises(ValueError):suite.check_selection(rows,expected_cases=count)
        with self.assertRaises(ValueError):suite.check_selection(rows+[rows[0]],expected_cases=3)

    def test_subset_execute_reports_actual_denominator_without_starting_other_cases(self):
        cases=[{'case_id':'case-'+str(i)} for i in range(3)]
        config={'cases':cases,'repair_protocol':'agent-feedback-v2','repair_rounds':3}
        for name,data in [('run-config.json',config),('progress.json',[{'phase':'completed'} for _ in cases]),('results.json',cases)]:
            (self.root/name).write_text(json.dumps(data))
        with patch.object(suite,'check_ready',return_value={'ready':True}),patch.object(suite,'agent_environment',return_value={}),patch.object(suite,'phase') as phase:
            result=suite.execute(self.root);self.assertEqual(result['selected_cases'],3);self.assertEqual(result['completed_cases'],3)
        phase.assert_not_called()

    def test_stop_and_missing_execute_prevent_any_work(self):
        self.assertFalse(suite.execution_allowed(self.root,False))
        (self.root/'STOP').write_text('paused')
        self.assertFalse(suite.execution_allowed(self.root,True))
        (self.root/'STOP').unlink()
        self.assertTrue(suite.execution_allowed(self.root,True))

    def test_frozen_file_change_is_rejected(self):
        file=self.root/'run-config.json';file.write_text('{}')
        (self.root/'freeze.json').write_text(json.dumps({'files':{'run-config.json':suite.sha(file)}}))
        suite.verify_freeze(self.root)
        file.write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError,'frozen_file_changed'):suite.verify_freeze(self.root)

    def test_incomplete_model_episode_cannot_be_automatically_recharged(self):
        self.assertFalse(suite.pending_case({'phase':'completed'}))
        self.assertTrue(suite.pending_case({'phase':'prepared'}))
        with self.assertRaisesRegex(ValueError,'manual_recovery_required'):
            suite.pending_case({'phase':'agent_running'})

    def test_local_input_hashes_checked_without_zip_dependency(self):
        case=self.root/'case';(case/'source/input').mkdir(parents=True);(case/'checksums').mkdir()
        raw=b'original source';(case/'source/input/toy.tar.gz').write_bytes(raw)
        checks={'aggregate_sha256':'aggregate','files':[{'path':'toy.tar.gz','bytes':len(raw),'sha256':suite.sha(case/'source/input/toy.tar.gz')}]}
        (case/'checksums/source-input.sha256.json').write_text(json.dumps(checks))
        metadata={'integrity':{'source_input_aggregate_sha256':'aggregate'}}
        self.assertEqual(len(suite.checked_inputs(case,metadata)),1)
        (case/'source/input/toy.tar.gz').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'source_hash_mismatch'):suite.checked_inputs(case,metadata)

    def test_public_dataset_paths_cannot_escape(self):
        case=self.root/'case';(case/'checksums').mkdir(parents=True)
        (case/'checksums/source-input.sha256.json').write_text(json.dumps({'aggregate_sha256':'a',
            'files':[{'path':'../key','bytes':1,'sha256':'bad'}]}))
        with self.assertRaisesRegex(ValueError,'unsafe_source_name'):
            suite.checked_inputs(case,{'integrity':{'source_input_aggregate_sha256':'a'}})

    def test_deepseek_profile_routes_worker_without_inherited_luna_credentials(self):
        config={'provider':'deepseek','model':'deepseek-flash',
                'endpoint':'https://api.deepseek.com/responses','billing_mode':'usage_only',
                'key_file':'/private/deepseek.key','agent_seconds':1200,'cpu_quota':2,'cpuset_cpus':'0,2'}
        ambient={'NOVACODE_API_KEY':'must-not-forward','NOVACODE_MODEL':'wrong',
                 'DEEPSEEK_API_KEY':'must-not-use','DEEPSEEK_RESPONSES_URL':'https://wrong',
                 'LONGCAT_API_KEY':'must-not-forward','PATH':'/bin'}
        env=suite.agent_environment(self.root,config,ambient)
        self.assertEqual(env['EVIDENT_PROVIDER'],'deepseek')
        self.assertEqual(env['DEEPSEEK_API_KEY_FILE'],'/private/deepseek.key')
        self.assertEqual(env['DEEPSEEK_BILLING_MODE'],'usage_only')
        self.assertEqual(env['EVIDENT_OFFICIAL_CPUS'],'2')
        self.assertEqual(env['EVIDENT_OFFICIAL_CPUSET_CPUS'],'0,2')
        self.assertNotIn('DEEPSEEK_API_KEY',env)
        self.assertFalse(any(k.startswith(('NOVACODE_','LONGCAT_')) for k in env))
        self.assertEqual(env['PATH'],'/bin')

    def test_legacy_luna_config_still_routes_only_to_luna(self):
        config={'provider':'novacode','model':'gpt-5.6-luna',
                'key_file':'/private/luna.key','billing_mode':'usage_only'}
        env=suite.agent_environment(self.root,config,{'DEEPSEEK_API_KEY':'not-forwarded'})
        self.assertEqual(env['EVIDENT_PROVIDER'],'novacode')
        self.assertEqual(env['NOVACODE_API_KEY_FILE'],'/private/luna.key')
        self.assertEqual(env['NOVACODE_MODEL'],'gpt-5.6-luna')
        self.assertFalse(any(k.startswith('DEEPSEEK_') for k in env))

    def test_frozen_profile_rejects_wrong_model_endpoint_billing_and_resources(self):
        original={'provider':'deepseek','model':'deepseek-flash',
                  'endpoint':'https://api.deepseek.com/responses','billing_mode':'usage_only'}
        self.assertEqual(suite.model_settings(original)['model'],'deepseek-flash')
        for changed in ({'model':'deepseek-v4-pro'},{'endpoint':'https://other/responses'},
                        {'provider':'unknown'},{'billing_mode':'metered'},
                        {'cpu_quota':0},{'cpuset_cpus':'0;echo private'}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                suite.model_settings({**original,**changed})

    def test_stopped_execute_does_not_check_credentials_or_start_a_phase(self):
        (self.root/'STOP').write_text('prepared only')
        with patch.object(suite,'check_ready') as ready,patch.object(suite,'phase') as phase:
            self.assertEqual(suite.execute(self.root)['status'],'stopped')
        ready.assert_not_called();phase.assert_not_called()

    def test_new_deepseek_profile_cannot_fall_back_to_luna_key(self):
        profile=self.root/'model.json'
        profile.write_text(json.dumps({'provider':'deepseek','model':'deepseek-flash'}))
        with self.assertRaisesRegex(ValueError,'model_profile_key_required'):
            suite.prepare(self.root,self.root,self.root/'selection.csv',self.root/'agent.zip',
                          self.root/'new-run',model_profile=profile)

    def test_profile_cannot_claim_unimplemented_reasoning_or_output_settings(self):
        for change in ({'reasoning_effort':'high'},{'max_output_tokens':32000}):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'provider_runtime_profile_mismatch'):
                suite.model_settings({'provider':'deepseek',**change})


if __name__=='__main__':unittest.main()
