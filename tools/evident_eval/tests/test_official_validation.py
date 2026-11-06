import hashlib
import json
import pathlib
import tempfile
import unittest
from tools.evident_eval import official_validation as official


class SimulatedTransport:
    simulation_only=True
    def __init__(self): self.calls=[]; self.receipt=None; self.crash=False
    def submit(self,intent):
        self.calls.append(intent)
        if self.crash: raise RuntimeError('ambiguous network result')
        return self.receipt
    def observe(self,intent): return self.receipt
    def fetch_log(self,receipt,destination):
        destination.write_bytes(b'compile main.c\nmain.c:4: error: x\n')
        return {'completeness':receipt.get('log_completeness','unknown')}


class OfficialTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name); bundle=self.root/'candidate.tar';bundle.write_bytes(b'synthetic fixture')
        self.ref=dict(path=str(bundle),bytes=bundle.stat().st_size,sha256=hashlib.sha256(bundle.read_bytes()).hexdigest())
        self.candidate=dict(case_id='c1',round=1,candidate_sha256='a'*64,original_sha256='b'*64,bundle=self.ref)
        self.contract=dict(experiment_id='fixture',suite='fixture-suite',supported_suites=['fixture-suite'],supported_cases=['c1','c2'],max_bundle_bytes=1024,max_batch_size=2,max_active_tasks=1,active_tasks=0,execution_enabled=False,website_write_enabled=False)
        self.transport=SimulatedTransport()
    def adapter(self,**kwargs): return official.OfficialAdapter(self.root/'state',self.contract,self.transport,simulation=True,**kwargs)
    def test_unknown_submit_recovery_and_late_receipt_never_resubmit(self):
        self.transport.crash=True
        value=self.adapter().submit([self.candidate]);self.assertEqual(value['status'],'unknown')
        self.assertEqual(len(list((self.root/'state'/'intents').glob('*.json'))),1)
        self.transport.receipt={'task_id':'task-1','status':'queued'}
        recovered=self.adapter().submit([self.candidate]);self.assertEqual(recovered['status'],'queued')
        self.assertEqual(len(self.transport.calls),1)
        self.assertEqual(self.adapter().recover()['task_id'],'task-1')
    def test_process_crash_after_intent_is_recoverable(self):
        def crash(intent): raise KeyboardInterrupt()
        self.transport.submit=crash
        with self.assertRaises(KeyboardInterrupt): self.adapter().submit([self.candidate])
        self.transport.receipt={'task_id':'task-1','status':'running'}
        self.assertEqual(self.adapter().recover()['status'],'running')
    def test_limits_and_invalid_identity_fail_before_intent(self):
        for update in ({'suite':'unsupported'},{'max_bundle_bytes':1},{'max_batch_size':0},{'active_tasks':1}):
            self.contract.update(update)
            with self.assertRaises(ValueError): self.adapter().submit([self.candidate])
            self.contract.update(suite='fixture-suite',max_bundle_bytes=1024,max_batch_size=2,active_tasks=0)
        bad={**self.candidate,'case_id':'outside'}
        with self.assertRaises(ValueError): self.adapter().submit([bad])
        self.assertFalse((self.root/'state'/'intents').exists())
    def test_same_round_batch_shares_one_bundle(self):
        other={**self.candidate,'case_id':'c2'}
        value=self.adapter().submit([self.candidate,other]);self.assertEqual(len(value['intent']['candidates']),2)
        with self.assertRaises(ValueError): self.adapter().submit([self.candidate,{**other,'round':2}])

    def test_shared_bundle_hash_is_streamed_once_without_trusting_other_case_ref(self):
        from unittest.mock import patch
        from tools.evident_eval import case_catalog
        other = {**self.candidate, 'case_id': 'c2'}
        with patch.object(case_catalog, 'sha', wraps=case_catalog.sha) as streamed:
            self.adapter()._payload([self.candidate, other])
        self.assertEqual(streamed.call_count, 1)
        other['bundle'] = {**self.ref, 'sha256': 'f'*64}
        with self.assertRaises(ValueError):
            self.adapter()._payload([self.candidate, other])
    def test_real_execution_rejected_before_intent_and_simulation_cannot_use_real_transport(self):
        with self.assertRaises(ValueError): official.OfficialAdapter(self.root/'real',self.contract,self.transport).submit([self.candidate])
        self.assertFalse((self.root/'real'/'intents').exists())
        self.transport.simulation_only=False
        with self.assertRaises(ValueError): self.adapter().submit([self.candidate])
    def test_login_expired_cancelled_and_timeout_preserved(self):
        for status in ('login_required','session_expired','cancelled','timeout'):
            self.transport.receipt={'task_id':'task-1','status':status}
            value=self.adapter().submit([self.candidate]);self.assertEqual(value['status'],status)
    def test_partial_log_binding_and_official_success(self):
        self.transport.receipt={'task_id':'task-1','status':'build_failed','cases':[{'case_id':'c1','status':'build_failed','phase':'compile','category':'source_failure','log_completeness':'public_excerpt','evidence_context':{'excerpt':'main.c:4: error: x','reason':'source location compiler diagnostic'},'structured_evidence':{'kind':'compiler_diagnostic','source':'official','phase':'compile','location':'main.c:4'}}]}
        value=self.adapter().submit([self.candidate]);row=value['feedback'][0]
        self.assertTrue(row['actionable']);self.assertEqual(row['log']['completeness'],'public_excerpt');self.assertTrue(pathlib.Path(row['log']['path']).is_file())
        self.transport.receipt={'task_id':'task-1','status':'succeeded','cases':[{'case_id':'c1','status':'succeeded','artifact_evidence':{'verified':True,'task_id':'task-1','candidate_sha256':'a'*64},'local_quality':'failed'}]}
        self.assertEqual(self.adapter().recover()['feedback'][0]['status'],'passed')
    def test_same_bundle_moved_on_disk_does_not_create_second_intent(self):
        first = self.adapter().submit([self.candidate])
        moved=self.root/'same-bytes.tar';moved.write_bytes(b'synthetic fixture')
        candidate={**self.candidate,'bundle':{**self.ref,'path':str(moved)}}
        with self.assertRaisesRegex(ValueError, 'official_immutable_intent_conflict'):
            self.adapter().submit([candidate])
        self.assertEqual(self.adapter().recover(first['intent']['intent_id'])['intent'], first['intent'])
        self.assertEqual(len(self.transport.calls),1)

    def test_attempt_separates_intents_and_legacy_id_remains_stable(self):
        adapter = self.adapter()
        legacy = official._intent_identity(adapter._payload([self.candidate]))
        self.assertEqual(legacy, '751d47ae10a6d8193deec5e325277a7975d444e9fe50662a6ef4b78d086de762')
        first = official._intent_identity(adapter._payload([{**self.candidate, 'attempt': 1}]))
        retry = official._intent_identity(adapter._payload([{**self.candidate, 'attempt': 2}]))
        self.assertEqual(len({legacy, first, retry}), 3)

    def test_receipt_cannot_change_task_candidate_or_case(self):
        self.transport.receipt={'task_id':'task-1','status':'queued'}
        self.adapter().submit([self.candidate])
        self.transport.receipt={'task_id':'other-task','status':'queued'}
        with self.assertRaises(ValueError): self.adapter().recover()
        self.transport.receipt={'task_id':'task-1','status':'failed','cases':[{'case_id':'c1','candidate_sha256':'f'*64,'status':'failed'}]}
        with self.assertRaises(ValueError): self.adapter().recover()
        self.transport.receipt={'task_id':'task-1','status':'failed','cases':[{'case_id':'outside','status':'failed'}]}
        with self.assertRaises(ValueError): self.adapter().recover()

    def test_enabled_flags_do_not_replace_fresh_hash_bound_authorization(self):
        transport=official.BrowserAssistedFileTransport(self.root/'receipts')
        self.contract.update(execution_enabled=True,website_write_enabled=True)
        adapter=official.OfficialAdapter(self.root/'real',self.contract,transport)
        for auth in (None,{'explicit':True,'scope':'official_development_validation','experiment_id':'fixture','intent_sha256':'wrong'}):
            with self.assertRaises(ValueError): adapter.submit([self.candidate],auth)
        self.assertFalse((self.root/'real').exists())

    def test_download_does_not_imply_full_log(self):
        self.transport.receipt={'task_id':'task-1','status':'failed','cases':[{'case_id':'c1','status':'failed','has_log':True}]}
        result=self.adapter().submit([self.candidate])
        self.assertEqual(result['feedback'][0]['log']['completeness'],'unknown')
        self.assertFalse(result['feedback'][0]['actionable'])
    def test_recovery_rejects_tampered_saved_intent(self):
        self.adapter().submit([self.candidate])
        path=next((self.root/'state'/'intents').glob('*.json'))
        value=json.loads(path.read_text());value['candidates'][0]['candidate_sha256']='f'*64
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError): self.adapter().recover()

    def test_browser_file_channel_requires_exact_intent_and_log_hash(self):
        result=self.adapter().submit([self.candidate]);intent=result['intent']
        receipts=self.root/'browser-receipts';receipts.mkdir()
        transport=official.BrowserAssistedFileTransport(receipts)
        self.assertEqual(transport.observe(intent)['status'],'external_browser_assistance_required')
        path=receipts/(intent['intent_id']+'.json')
        path.write_text(json.dumps({'intent_id':intent['intent_id'],'intent_sha256':'wrong','status':'queued'}))
        with self.assertRaises(ValueError): transport.observe(intent)
        log=receipts/'raw.log';log.write_bytes(b'fixture public excerpt')
        destination=self.root/'download.log'
        ref={'path':str(log),'bytes':len(log.read_bytes()),'sha256':hashlib.sha256(log.read_bytes()).hexdigest(),'completeness':'public_excerpt'}
        metadata=transport.fetch_log({'log':ref},destination)
        self.assertEqual(destination.read_bytes(),b'fixture public excerpt');self.assertEqual(metadata['completeness'],'public_excerpt')
        with self.assertRaises(ValueError): transport.fetch_log({'log':{**ref,'sha256':'wrong'}},destination)
    def test_short_intent_path_collision_never_recovers_another_full_id(self):
        result=self.adapter().submit([self.candidate]);identity=result['intent']['intent_id']
        collision=identity[:24]+('0' if identity[24]!='0' else '1')+identity[25:]
        self.assertEqual(self.adapter().intent_path(identity),self.adapter().intent_path(collision))
        with self.assertRaisesRegex(ValueError,'collision'):self.adapter().recover(collision)

    def _source_failure(self, case='c1'):
        return {'case_id': case, 'status': 'build_failed', 'phase': 'compile',
                'category': 'source_failure', 'log_completeness': 'public_excerpt',
                'evidence_context': {'excerpt': 'main.c:4: error: x', 'reason': 'compiler diagnostic'},
                'structured_evidence': {'kind': 'compiler_diagnostic', 'source': 'official',
                                        'phase': 'compile', 'location': 'main.c:4'}}

    def _success(self, case='c2'):
        return {'case_id': case, 'status': 'succeeded',
                'artifact_evidence': {'verified': True, 'task_id': 'task-1', 'candidate_sha256': 'a'*64}}

    def test_archive_receipt_before_late_log_and_resolve_other_case(self):
        self.transport.receipt = {'task_id': 'task-1', 'status': 'running',
                                  'cases': [self._source_failure(), self._success()]}
        original_fetch = self.transport.fetch_log
        def fetch_after_archival(row, destination):
            receipts = self.root/'state'/'receipts'
            self.assertTrue(any(json.loads(path.read_text()) == self.transport.receipt
                                for path in receipts.rglob('*.json')))
            state = next((self.root/'state'/'states').glob('*.json'))
            self.assertEqual(json.loads(state.read_text())['task_id'], 'task-1')
            raise FileNotFoundError('log will arrive later')
        self.transport.fetch_log = fetch_after_archival
        result = self.adapter().submit([self.candidate, {**self.candidate, 'case_id': 'c2'}])
        self.assertEqual(result['case_observations']['c1']['state'], 'pending_log')
        self.assertEqual([row['case_id'] for row in result['feedback']], ['c2'])
        self.transport.fetch_log = original_fetch
        self.transport.receipt = {'task_id': 'task-1', 'status': 'running'}
        recovered = self.adapter().recover()
        self.assertEqual({row['case_id']: row['actionable'] for row in recovered['feedback']}, {'c1': True, 'c2': False})
        self.assertNotEqual(recovered['case_receipt_refs']['c1'], recovered['receipt_ref'])
        self.assertEqual(len(self.transport.calls), 1)

    def test_partial_and_nonterminal_observations_retain_original_case_receipt(self):
        self.transport.receipt = {'task_id': 'task-1', 'status': 'running', 'cases': [self._source_failure()]}
        result = self.adapter().submit([self.candidate, {**self.candidate, 'case_id': 'c2'}])
        original = result['case_receipt_refs']['c1']
        self.transport.receipt = {'task_id': 'task-1', 'status': 'running',
                                  'cases': [{'case_id': 'c1', 'status': 'queued'}, self._success()]}
        result = self.adapter().recover()
        self.assertEqual(result['case_receipt_refs']['c1'], original)
        self.assertNotEqual(result['case_receipt_refs']['c2'], original)
        self.assertTrue(next(row for row in result['feedback'] if row['case_id']=='c1')['actionable'])
        self.transport.receipt = {'status': 'login_required'}
        result = self.adapter().recover()
        self.assertEqual(result['case_receipt_refs']['c1'], original)
        self.assertNotEqual(result['receipt_ref'], original)
        proof = json.loads(pathlib.Path(original['path']).read_text())
        raw = json.loads(pathlib.Path(proof['raw_receipt']['path']).read_text())
        self.assertEqual(raw['cases'][0]['status'], 'build_failed')

    def test_invalid_log_does_not_hide_valid_sibling_or_get_actionable(self):
        self.transport.receipt = {'task_id': 'task-1', 'status': 'running',
                                  'cases': [self._source_failure(), self._success()]}
        def bad_log(row, destination):
            raise ValueError('browser_log_identity_mismatch')
        self.transport.fetch_log = bad_log
        result = self.adapter().submit([self.candidate, {**self.candidate, 'case_id': 'c2'}])
        self.assertEqual(result['case_observations']['c1']['state'], 'invalid')
        self.assertEqual([row['case_id'] for row in result['feedback']], ['c2'])
        self.assertNotIn('c1', result['case_receipt_refs'])

    def test_explicit_source_failure_with_absent_log_waits_for_evidence(self):
        failed = self._source_failure()
        del failed['log_completeness']
        self.transport.receipt = {'task_id': 'task-1', 'status': 'build_failed', 'cases': [failed]}
        result = self.adapter().submit([self.candidate])
        self.assertEqual(result['case_observations']['c1']['state'], 'pending_log')
        self.assertEqual(result['feedback'], [])

    def test_transport_cannot_upgrade_declared_public_excerpt(self):
        self.transport.receipt = {'task_id': 'task-1', 'status': 'build_failed',
                                  'cases': [self._source_failure()]}
        original_fetch = self.transport.fetch_log
        def mislabel(row, destination):
            original_fetch(row, destination)
            return {'completeness': 'full_public'}
        self.transport.fetch_log = mislabel
        result = self.adapter().submit([self.candidate])
        self.assertEqual(result['case_observations']['c1']['state'], 'invalid')
        self.assertFalse(result['feedback'])

    def test_case_without_explicit_status_does_not_inherit_task_success(self):
        row = self._success('c1')
        del row['status']
        self.transport.receipt = {'task_id': 'task-1', 'status': 'succeeded', 'cases': [row]}
        self.assertEqual(self.adapter().submit([self.candidate])['feedback'][0]['status'], 'unknown')

    def test_service_waits_for_raw_official_succeeded_status(self):
        from tools.evident_eval.validation_rounds_service import ServiceRuntime
        adapter = self.adapter()
        runtime = ServiceRuntime({'experiment_id': 'fixture'}, official_adapter=adapter, simulation=True)
        request = dict(experiment_id='fixture', case_id='c1', round=1, attempt=1, task_id='stage',
                       route='official', candidate_sha256='a'*64, original_sha256='b'*64,
                       bundle_sha256=self.ref['sha256'], candidate={'tree_sha256': 'a'*64, 'bundle': self.ref})
        self.transport.receipt = {'task_id': 'task-1', 'status': 'passed',
                                  'cases': [{**self._success('c1'), 'status': 'passed'}]}
        self.assertEqual(runtime.perform_validation(request, self.root/'stage')['state'], 'unknown')
        self.transport.receipt = {'task_id': 'task-1', 'status': 'succeeded', 'cases': [self._success('c1')]}
        self.assertEqual(runtime.observe_validation(request, self.root/'stage')['result']['feedback']['raw_status'], 'succeeded')
        self.assertEqual(len(self.transport.calls), 1)
