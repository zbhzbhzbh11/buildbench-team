"""Original CLI and native suite joint assertions, never a mock classifier."""
import json,os,shutil,tempfile,unittest
from pathlib import Path
from tools.evident_eval.tests.layered_joint_fixture import run_case


class JointIntegration(unittest.TestCase):
    def case(self,label,**kwargs):
        temp=tempfile.TemporaryDirectory(prefix='evident-joint-');self.addCleanup(temp.cleanup)
        root=Path(temp.name)/label
        try:return run_case(root,**kwargs)
        finally:
            evidence=Path(os.environ['EVIDENT_ACCEPTANCE_DIR'])/'joint'/label
            evidence.parent.mkdir(parents=True,exist_ok=True)
            if root.exists():shutil.copytree(root,evidence)

    def test_I01_trusted_failure_and_signal_reach_real_suite(self):
        for label,kwargs in (('exit7',{}),('signal11',{'signal':11}),('exit0-no-artifact',{'exit_code':0})):
            with self.subTest(label=label):
                record=self.case(label,**kwargs);feedback=record['result']['baseline']
                self.assertEqual(record['target_starts'],1)
                self.assertEqual(feedback['target_outcome']['signal'],kwargs.get('signal'))
                self.assertEqual(feedback['target_outcome']['exit_code'],None if kwargs.get('signal') else kwargs.get('exit_code',7))
                self.assertEqual(feedback['status'],'build_failed')
                self.assertGreater(record['provider_calls'],0)

    def test_I11_actual_supervisor_ipc_receipt_conflicts_both_orders_block_provider(self):
        for actual,receipt in ((0,7),(7,0)):
            with self.subTest(actual=actual,receipt=receipt):
                record=self.case(f'conflict-{actual}-{receipt}',exit_code=actual,conflicting_receipt_exit=receipt)
                feedback=record['result']['baseline']
                self.assertEqual(record['target_starts'],1)
                self.assertEqual(record['provider_calls'],0)
                self.assertEqual(record['result']['status'],'environment_blocked')
                self.assertEqual(feedback['target_outcome']['resolution_status'],'outcome_conflict')
                self.assertFalse(feedback['target_outcome']['result_known'])

    def test_I03_real_RPM_artifacts_survive_observer_failure(self):
        rows=[]
        for fault in (False,True):
            record=self.case('artifacts-'+str(fault),exit_code=0,artifacts=True,observer_fail=fault)
            baseline=record['result']['baseline'];rows.append(baseline)
            self.assertEqual(baseline['status'],'success',baseline)
            self.assertEqual(record['target_starts'],1);self.assertEqual(record['provider_calls'],0)
            self.assertEqual(baseline['target_outcome']['exit_code'],0)
            self.assertEqual(len(baseline['artifacts']),1)
            self.assertTrue(all(item['rpm_query_ok'] for item in baseline['artifacts']))
            output=Path(baseline['log_path']).parent
            original=json.loads((output/'build-result.json').read_bytes())
            pins=json.loads((Path(__file__).parent/'fixtures/layered_acceptance/synthetic_rpm_pins.json').read_bytes())
            self.assertEqual({item['kind'] for item in original['artifacts']},{'binary','source'})
            self.assertEqual(len(original['artifacts']),2)
            self.assertEqual({item['sha256'] for item in original['artifacts']},{item['sha256'] for item in pins['artifacts'].values()})
            self.assertTrue(all(item['rpm_query_ok'] for item in original['artifacts']))
        self.assertEqual([item['sha256'] for item in rows[0]['artifacts']],[item['sha256'] for item in rows[1]['artifacts']])

    def test_I11_late_conflict_before_provider_dispatch(self):
        record=self.case('late-conflict',exit_code=0,late_conflict=True)
        feedback=record['result']['baseline']
        self.assertEqual(record['provider_calls'],0);self.assertEqual(record['target_starts'],1)
        self.assertEqual(record['result']['status'],'environment_blocked')
        self.assertEqual(feedback['target_outcome']['resolution_status'],'outcome_conflict')
        self.assertIsNone(feedback['target_outcome']['exit_code'])

    def test_L02_default_detail_pressure_zero_segv_abrt(self):
        for sig in (None,11,6):
            with self.subTest(signal=sig):
                record=self.case('pressure-'+str(sig),exit_code=0,signal=sig,detail_pressure=True,observer_fail=True)
                fact=record['result']['baseline']['target_outcome']
                self.assertEqual(fact['signal'],sig);self.assertEqual(fact['exit_code'],0 if sig is None else None)
                self.assertEqual(record['target_starts'],1);self.assertTrue(record['container_absent'])
                pressure=json.loads(Path(record['result']['baseline']['log_path']).parent.joinpath('synthetic-detail-pressure.json').read_bytes())
                self.assertGreater(pressure['input_bytes'],64*1024**2);self.assertGreater(pressure['dropped_records'],0)

    def test_I06_cancel_observer_failure_and_same_request_reentry(self):
        record=self.case('cancel-reentry',cancel_reentry=True,observer_fail=True,receipt_fail=True,detail_pressure=True)
        feedback=record['result']['baseline'];fact=feedback['target_outcome']
        self.assertEqual(fact['control_state'],'cancelled')
        self.assertEqual(record['target_starts'],1);self.assertEqual(record['provider_calls'],0)
        self.assertTrue(record['container_absent']);self.assertEqual(feedback['status'],'environment_error')
        receipt=json.loads(Path(feedback['log_path']).parent.joinpath('cancel-reentry.json').read_bytes())
        self.assertEqual(receipt['starts'],['started']);self.assertFalse(receipt['descendant_alive'])

    def test_I01_I10_candidate_independent_official_phase_returns_to_same_agent(self):
        record=self.case('candidate-phase',candidate_chain=True,receipt_fail=True,observer_fail=True,detail_pressure=True)
        result=record['result'];candidate=result['rounds'][0]['candidate']
        self.assertEqual(candidate['target_outcome']['exit_code'],7)
        self.assertEqual(candidate['status'],'build_failed')
        self.assertTrue(candidate['suite_outcome_received']);self.assertTrue(candidate['suite_official_result_received'])
        self.assertEqual(result['agent_processes_started'],1);self.assertEqual(len(result['agent']['rounds']),2)
        self.assertEqual(record['target_starts'],1);self.assertTrue(record['container_absent'])
        self.assertEqual(len(record['phase_processes']),1)
        self.assertNotEqual(record['phase_processes'][0]['pid'],os.getpid())
        clock=record['time_accounting'][0]
        self.assertEqual(clock['total'],1200);self.assertEqual(clock['round'],1)
        self.assertAlmostEqual(clock['paused'],candidate['target_wait_seconds'],places=4)
        self.assertAlmostEqual(clock['elapsed']-clock['active'],clock['paused'],places=3)
        self.assertGreater(clock['active'],record['phase_processes'][0]['elapsed']-clock['paused']-.5)

    def test_L08_original_large_log_positive_view_zero_and_seven(self):
        import hashlib
        pins=json.loads((Path(__file__).parent/'fixtures/layered_acceptance/joint-log-fixture-v2.json').read_bytes())['L08']
        for code in (0,7):
          hashes=[]
          for mode in ('off','failure_detail'):
            with self.subTest(code=code,mode=mode):
                record=self.case('positive-log-'+str(code)+'-'+mode,exit_code=code,noise_bytes=pins['noise_bytes'],trace_mode=mode,dependency_failure=True)
                feedback=record['result']['baseline'];source=Path(feedback['log_path']);view=feedback['log_observation']
                original=json.loads(source.with_name('build-result.json').read_bytes())
                self.assertEqual(original['status'],'unresolvable')
                self.assertGreater(source.stat().st_size,256*1024**2)
                with source.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
                hashes.append(digest)
                self.assertEqual(view['source_sha256'],digest);self.assertTrue(view['source_final'])
                self.assertTrue(view['source_complete']);self.assertTrue(view['view_truncated'])
                self.assertFalse(view['official_classifier_input'])
                self.assertLessEqual(view['view_bytes'],2*65536+256)
                self.assertEqual(view['view_sha256'],hashlib.sha256(Path(view['view_path']).read_bytes()).hexdigest())
                self.assertEqual([(r['start'],r['end']) for r in view['source_ranges']],[(0,65536),(source.stat().st_size-65536,source.stat().st_size)])
                self.assertEqual(view['gaps'],[[65536,source.stat().st_size-65536]])
                with source.open('rb') as stream:
                    for r in view['source_ranges']:
                        stream.seek(r['start']);self.assertEqual(hashlib.sha256(stream.read(r['end']-r['start'])).hexdigest(),r['sha256'])
                self.assertIn('error: synthetic failure at tail',Path(view['view_path']).read_text())
                self.assertIn('[build-case] [event]',Path(view['view_path']).read_text())
                self.assertEqual(feedback['target_outcome']['exit_code'],code)
                with source.open('rb') as stream:
                    self.assertIn(pins['prefix'].encode(),stream.read(65536))
                    stream.seek(-512,2);self.assertIn(b'\xff',stream.read())
          with self.subTest(code=code,comparison='strict_full_raw_sha'):
            self.assertEqual(len(hashes),2);self.assertEqual(hashes[0],hashes[1])

    def test_I02_I10_original_large_log_view_and_receipt_faults(self):
        for label,kwargs in (('large-log',{'observer_fail':True,'receipt_fail':True,'view_fail':True,'detail_pressure':True}),
                             ('no-delivery',{'receipt_fail':True,'channel_fail':True}),
                             ('source-io',{'noise_bytes':2*1024**2,'source_io_fail':True})):
            with self.subTest(label=label):
                record=self.case(label,**kwargs);feedback=record['result']['baseline']
                self.assertEqual(record['target_starts'],1)
                if label=='no-delivery':
                    self.assertIsNone(feedback['target_outcome']);self.assertEqual(record['provider_calls'],0)
                    self.assertEqual(feedback['status'],'environment_error')
                else:
                    self.assertEqual(feedback['target_outcome']['exit_code'],7)
                    self.assertEqual(feedback['status'],'build_failed');self.assertGreater(record['provider_calls'],0)
                if label=='large-log':
                    self.assertFalse(feedback['target_outcome']['receipt_persisted'])
                    pressure=json.loads((Path(feedback['log_path']).parent/'synthetic-detail-pressure.json').read_bytes())
                    self.assertGreater(pressure['input_bytes'],64*1024**2)
                    self.assertGreater(pressure['dropped_records'],0)
