import copy,importlib,json,pathlib,tempfile,unittest
from unittest.mock import patch


class WorkflowExperimentTests(unittest.TestCase):
    def test_stability_budget_version_preserves_historical_eight_and_caps_twelve(self):
        m=self.module()
        self.assertEqual(m.PREFLIGHT_BUDGET['directed_tests'],8)
        self.assertEqual(m.STABILITY_BUDGET['directed_tests'],12)
        self.assertEqual(m.STABILITY_BUDGET['total_http'],6)
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            paths=m.stability_paths(root,root/'home','20261010T122049')
            paths['raw'].mkdir(parents=True)
            m.save_new(paths['raw']/'preparation.json',{'budget_version':'schema-cysignals-stability.1'})
            self.assertEqual(m.preflight_budget(paths),m.STABILITY_BUDGET)
            self.assertEqual(m.resolve_preflight_paths(root,root/'home','20261010T122049'),paths)
            old=m.preflight_paths(root,root/'home','20261010T113220')
            old['raw'].mkdir(parents=True);m.save_new(old['raw']/'preparation.json',{'history':[]})
            self.assertEqual(m.preflight_budget(old),m.PREFLIGHT_BUDGET)

    def test_stability_accounting_distinguishes_meter_from_numbered_receipt(self):
        m=self.module()
        from agent.src.budget import Ledger
        from tools.formal_case_validation import BuildMeter
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);paths=m.stability_paths(root,root/'home','20261010T122049')
            paths['raw'].mkdir(parents=True)
            m.save_new(paths['raw']/'preparation.json',{'budget_version':'schema-cysignals-stability.1'})
            Ledger(paths['ledger'],max_cny=3,max_attempts=6,provider_limits={'deepseek':6})
            BuildMeter(paths['meter'],max_build_calls=4)
            for name,cap in (('directed-tests.json',12),('hypotheses.json',3)):
                m.save_new(paths['raw']/name,{'max_attempts':cap,'attempts':[]})
            m.save_new(paths['raw']/'directed-1-resources.json',{'samples':[]})
            m.check_preflight_accounting(paths)
            m.save_new(paths['raw']/'directed-1.json',{'attempt':1,'exit_code':0})
            with self.assertRaises(ValueError):m.check_preflight_accounting(paths)

    def test_local_mitigation_requires_evidence_and_matching_configuration(self):
        m=self.module()
        configuration={'cpus':'0'}
        with self.assertRaises(ValueError):m.assert_timing_resolution({'root_cause_status':'unresolved'},configuration)
        with self.assertRaises(ValueError):m.assert_timing_resolution({'root_cause_status':'bounded_mitigation_verified'},configuration)
        evidence={'root_cause_status':'bounded_mitigation_verified','configuration':configuration,
            'observation_control_passed':True,'planned_matrix_completed':True,'mitigation_evidence_sha256':'a'*64}
        m.assert_timing_resolution(evidence,configuration)
        with self.assertRaises(ValueError):m.assert_timing_resolution(evidence,{'cpus':'2'})

    def test_production_AB_cannot_bypass_prepared_case_ready(self):
        m=self.module()
        for phase in ('prepare','freeze','A','B','validate'):
            with self.subTest(phase=phase),self.assertRaises(ValueError):m.require_prepared_case(phase,None)
            m.require_prepared_case(phase,'preflight-run')
    def test_interface_freeze_is_independent_but_cannot_authorize_case(self):
        m=self.module()
        freeze=m.interface_conditions('b',{'B':'snapshot'},'schema','knowledge','synthetic','environment','accounting')
        m.assert_interface_conditions(freeze,copy.deepcopy(freeze))
        self.assertNotIn('original_control',freeze)
        with self.assertRaises(ValueError):m.assert_conditions(freeze,freeze)
        for key in ('code_commit','agent_hashes','tool_schema_sha256','knowledge_sha256','synthetic_input_sha256',
                    'synthetic_environment_sha256','accounting_identity_sha256','model','budget'):
            changed=copy.deepcopy(freeze);changed[key]='changed'
            with self.subTest(key=key),self.assertRaises(ValueError):m.assert_interface_conditions(freeze,changed)

    def test_preflight_caps_and_missing_ledger_fail_closed(self):
        m=self.module()
        self.assertEqual(m.PREFLIGHT_BUDGET['total_http'],6)
        self.assertEqual(m.PREFLIGHT_BUDGET['smoke_attempts'],2)
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            paths=m.preflight_paths(root,root,'20261010T113220')
            with self.assertRaises(ValueError):m.check_preflight_accounting(paths)
            self.assertFalse(paths['ledger'].exists())

    def test_case_readiness_requires_two_causal_controls_and_same_B_smoke(self):
        m=self.module()
        result={'status':'build_failed','phase':'build','source_tree_sha256':'source','candidate_sha256':'candidate',
                'environment_sha256':'formal','validation_environment_sha256':'actual','build_configuration_sha256':'config',
                'profile':{'platform':'linux/amd64'},'cleanup_confirmed':True,'attempt_id':'1','source_dir':'/original-1'}
        controls=[{'result':copy.deepcopy(result),'failure_reproduced':True,'shared_error_signatures':["help2man: can't get `--help' info"]} for _ in range(2)]
        controls[1]['result'].update(attempt_id='2',source_dir='/original-2')
        interface={'code_commit':'B','agent_hashes':{'B':'snapshot'}}
        smoke={'interface_passed':True,'code_commit':'B','agent_hashes':{'B':'snapshot'}}
        m.assert_preflight_ready(controls,interface,smoke)
        for bad in (controls[:1], [controls[0],controls[0]], [controls[0],dict(controls[1],failure_reproduced=False)],
                    [controls[0],dict(controls[1],result=dict(result,validation_environment_sha256='other'))],
                    [dict(c,shared_error_signatures=['make: *** Error 2']) for c in controls]):
            with self.assertRaises(ValueError):m.assert_preflight_ready(bad,interface,smoke)
        with self.assertRaises(ValueError):m.assert_preflight_ready(controls,interface,dict(smoke,code_commit='old'))

    def test_completed_build_evidence_rejects_reset_meter(self):
        m=self.module()
        from agent.src.budget import Ledger
        from tools.formal_case_validation import BuildMeter
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);paths=m.preflight_paths(root,root/'home','20261010T113220')
            paths['raw'].mkdir(parents=True)
            Ledger(paths['ledger'],max_cny=3,max_attempts=6,provider_limits={'deepseek':6})
            BuildMeter(paths['meter'],max_build_calls=4)
            m.save_new(paths['raw']/'diagnostic-1.json',{'result':{'attempt_id':'spent','status':'build_failed','cleanup_confirmed':True}})
            with self.assertRaises(ValueError):m.check_preflight_accounting(paths)

    def test_prepared_AB_requires_production_ready_evidence(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises((ValueError,FileNotFoundError)):
                m.check_case_ready(pathlib.Path(directory),pathlib.Path(directory),'20261010T113220')

    def test_generic_make_exit_is_not_a_causal_signature(self):
        m=self.module()
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'build.log'
            path.write_text('make[1]: *** [check-doctest] Error 1\nmake: *** [binary] Error 2\n')
            self.assertEqual(m.helpers.failure_signatures(path),set())

    def test_preflight_smoke_enters_without_case_freeze_or_control(self):
        m=self.module()
        from agent.src.budget import Ledger
        from tools.formal_case_validation import BuildMeter
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);paths=m.preflight_paths(root,root/'home','20261010T113220')
            paths['raw'].mkdir(parents=True);paths['native'].mkdir(parents=True)
            m.save_new(paths['raw']/'preparation.json',{'history':[]})
            Ledger(paths['ledger'],max_cny=3,max_attempts=6,provider_limits={'deepseek':6})
            BuildMeter(paths['meter'],max_build_calls=4)
            host=root/'repo';(host/'tools').mkdir(parents=True)
            names=('formal_case_validation.py','deepseek_repair_workflow_experiment.py')
            for name in names:(host/'tools'/name).write_text('fixture')
            freeze=m.interface_conditions('B',{'B':'snapshot'},'schema','knowledge','input','env','accounting')
            freeze['host_hashes']={n:m.sha_file(host/'tools'/n) for n in names}
            m.save_new(paths['raw']/'interface-freeze.json',freeze)
            with patch.object(m,'REPO',host),patch.object(m,'current_interface',return_value=freeze),patch.object(m,'execute_model_phase') as execute:
                m.preflight_interface(paths,'smoke')
                execute.assert_called_once_with(paths,freeze,'smoke',attempt_name='smoke-1',ledger_cap=6)
                with self.assertRaises(ValueError):m.preflight_interface(paths,'A')
            self.assertFalse((paths['raw']/'freeze.json').exists())
            self.assertFalse((paths['raw']/'original-control.json').exists())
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
