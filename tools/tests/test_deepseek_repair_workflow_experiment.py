import copy,importlib,json,pathlib,tempfile,unittest
from unittest.mock import patch


class WorkflowExperimentTests(unittest.TestCase):
    def test_verified_repair_uses_roundtrip_helper_status_and_bound_environment(self):
        m=self.module()
        replay={'modified_paths':['input/main.c']}
        source={'status':'repacked','roundtrip_tree_sha256':'current'}
        baseline={'validation_environment_sha256':'env'}
        build={'status':'success','validation_environment_sha256':'env'}
        self.assertTrue(m.repair_verified(replay,source,build,baseline))
        self.assertFalse(m.repair_verified(replay,source,dict(build,status='build_failed'),baseline))
        self.assertFalse(m.repair_verified(replay,source,dict(build,validation_environment_sha256='different'),baseline))
        self.assertFalse(m.repair_verified({'modified_paths':[]},source,build,baseline))

    def test_A_validation_failure_does_not_block_B_or_retry_A(self):
        m=self.module()
        for failure_stage in ('replay','source_roundtrip'):
            with self.subTest(failure_stage=failure_stage),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory);native=root/'native';dest=root/'raw';dest.mkdir()
                for label in ('A','B'):
                    (native/'runs'/label/'work/repo').mkdir(parents=True)
                    (dest/(label+'.json')).write_text(json.dumps({'candidate':{'candidate_sha256':'source'},'environment_sha256':'env','environment':{}}))
                freeze={'original_control':{'result':{'validation_environment_sha256':'env'},'result_sha256':'original'}}
                def replay(original,modified,output):
                    if failure_stage=='replay' and 'A' in modified.parts:raise ValueError('build_or_test_bypass')
                    return {'modified_paths':['input/main.c'],'replay':str(root/'replay')}
                def roundtrip(work,output,paths):
                    if failure_stage=='source_roundtrip' and work.name=='A':raise ValueError('source_roundtrip_bytes_or_modes_mismatch:main.c')
                    return {'status':'repacked'}
                with patch('tools.formal_case_validation.clean_replay',side_effect=replay) as r,\
                     patch('tools.formal_case_validation.source_roundtrip',side_effect=roundtrip) as s,\
                     patch('tools.formal_case_validation.validate_target',return_value={'status':'success','validation_environment_sha256':'env'}) as b:
                    m.validate_candidates(native,dest,freeze,object(),{})
                a=json.loads((native/'validation/A/combined.json').read_text())
                result=json.loads((native/'validation/B/combined.json').read_text())
                self.assertFalse(a['repair_verified']);self.assertEqual(a['failure']['stage'],failure_stage)
                self.assertTrue(result['repair_verified']);self.assertEqual(r.call_count,2);self.assertEqual(b.call_count,1)

    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.deepseek_repair_workflow_experiment'))
        return importlib.import_module('tools.deepseek_repair_workflow_experiment')

    def test_new_paths_cannot_share_historical_accounting(self):
        m=self.module()
        p=m.experiment_paths(pathlib.Path('/project'),pathlib.Path('/home/user'),'20261010T150000')
        self.assertIn('deepseek-repair-workflow-20261010T150000',str(p['raw']))
        self.assertNotIn('deepseek-context-budget',str(p['ledger']))
        with self.assertRaises(ValueError):m.experiment_paths(pathlib.Path('/p'),pathlib.Path('/u'),'../old')

    def test_history_is_linked_by_hash_and_cannot_disappear_or_change(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            for name in m.HISTORY_FILES:
                target=root/name; target.parent.mkdir(parents=True,exist_ok=True);target.write_text('{}')
            association=m.history_association(root)
            self.assertEqual(association['run_id'],m.HISTORY_RUN_ID)
            m.check_history(association)
            (root/m.HISTORY_FILES[0]).write_text('{"changed":true}')
            with self.assertRaises(ValueError):m.check_history(association)

    def test_freeze_is_write_once_and_missing_accounting_cannot_reset(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);p=root/'freeze.json'
            m.save_new(p,{'id':'frozen'})
            with self.assertRaises(FileExistsError):m.save_new(p,{'id':'changed'})
            with self.assertRaises(ValueError):m.require_accounting({'ledger':root/'ledger','meter':root/'meter'})

    def test_B_requires_successful_smoke_and_one_completed_A(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            with self.assertRaises(ValueError):m.assert_stage_order(root,'B')
            (root/'smoke.json').write_text(json.dumps({'interface_passed':True}))
            with self.assertRaises(ValueError):m.assert_stage_order(root,'B')
            (root/'A.json').write_text('{}')
            m.assert_stage_order(root,'B')
            (root/'smoke.json').write_text(json.dumps({'interface_passed':False}))
            with self.assertRaises(ValueError):m.assert_stage_order(root,'A')

    def test_wire_and_workflow_metrics_keep_first_actual_events(self):
        m=self.module()
        report={'workflow':{'first_effective_diagnosis':{'attempt':2},'first_candidate_plan':{'attempt':2},
                          'first_apply_attempt':{'attempt':3},'first_applied':None},
                'requests':[{'sent':True,'attempt':1,'input_bytes':100,'usage':{'prompt_tokens':20}},
                            {'sent':False,'not_sent_reason':'next_request_reservation_insufficient'}],
                'progress':[{'attempt':1,'reasoning_progress':0,'workflow_phase':'locate'}]}
        result=m.workflow_metrics(report)
        self.assertIsNone(result['first_applied'])
        self.assertEqual(result['first_effective_diagnosis']['attempt'],2)
        self.assertEqual(len(result['sent_rounds']),1)
        self.assertEqual(result['unsent_preflight']['not_sent_reason'],'next_request_reservation_insufficient')

    def test_fixed_A_and_complete_freeze_bindings_are_checked(self):
        m=self.module()
        freeze={'baseline_commit':m.BASELINE,'model':m.MODEL,'case_id':m.CASE_ID,'rag':True,
            'budget':m.BUDGET,'input_sha256':'input','candidate_sha256':'source','environment_sha256':'env',
            'knowledge_sha256':'knowledge','agent_hashes':{'A':'a','B':'b'}}
        current=copy.deepcopy(freeze)
        m.assert_conditions(freeze,current)
        for key in ('baseline_commit','input_sha256','knowledge_sha256','budget','model','agent_hashes'):
            changed=copy.deepcopy(current);changed[key]='changed'
            with self.assertRaises(ValueError):m.assert_conditions(freeze,changed)
