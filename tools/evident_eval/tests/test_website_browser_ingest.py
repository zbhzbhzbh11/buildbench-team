import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import official_validation as official
from tools.evident_eval.website_browser_ingest import ingest


class BrowserIngestTests(unittest.TestCase):
    def setUp(self):
        # The real Windows ingest contract admits browser logs on D:.
        drive = Path(__file__).resolve().parents[3] if os.name == 'nt' else None
        tmp = tempfile.TemporaryDirectory(dir=drive)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipts = self.root/'browser-receipts'
        self.task = 'DV-20261106T134232Z-0123abcd'
        self.base = f'https://matrix.cstcloud.cn/build-bench/api/development-validations/{self.task}'
        self.bundle = {'sha256': 'b'*64, 'bytes': 321, 'path': str(self.root/'candidate.zip')}
        self.candidates = [
            dict(case_id=cid, round=2, attempt=2, candidate_sha256=sha*64,
                 original_sha256='d'*64, bundle=self.bundle)
            for cid, sha in (('case-a','a'), ('case-b','c'))
        ]
        payload = official.group_payload('runner-fixture', 'development-recommended-v1', False, self.candidates)
        self.intent = dict(payload, intent_id=official._intent_identity(payload), intent_sha256=official.digest(payload))
        self.intent_path = self.root/'official'/'intents'/(self.intent['intent_id'][:24]+'.json')
        official._write(self.intent_path, self.intent)
        self.run = {
            'schema_version': '0.1', 'run_id': self.task, 'status': 'completed',
            'development_only': True, 'leaderboard_impact': 'none',
            'suite': {'suite_id': 'development-recommended-v1', 'case_count': 200},
            'bundle': {'filename': 'candidate.zip', 'size_bytes': 321, 'sha256': 'b'*64},
            'progress': {'total': 2, 'completed': 2},
        }
        self.cases = {'schema_version': '0.1', 'total': 2, 'cases': [
            self.case('case-a', 'succeeded', 'succeeded', 'succeeded'),
            self.case('case-b', 'failed', 'failed', 'not_reached'),
        ]}
        self.log = self.root/'raw-build.log'
        self.log.write_bytes(b'compile main.c\r\nmain.c:4: error: broken syntax\r\n')
        self.log_entry = dict(case_id='case-b', path=str(self.log),
            source_url=f'{self.base}/cases/case-b/log?download=1', bytes=self.log.stat().st_size,
            sha256=hashlib.sha256(self.log.read_bytes()).hexdigest(), completeness='public_excerpt')

    def case(self, cid, status, target, artifact):
        return dict(case_id=cid, status=status, attempt=1, message='case receipt', log={'available': True},
            steps=[{'name':'Target build','status':target}, {'name':'Artifact verification','status':artifact}])

    def ingest(self, log=None, url=None):
        run_path, cases_path, logs_path = (self.root/name for name in ('raw-run.json','raw-cases.json','logs.json'))
        run_path.write_text(json.dumps(self.run), encoding='utf-8')
        cases_path.write_text(json.dumps(self.cases), encoding='utf-8')
        if log is not None:
            logs_path.write_text(json.dumps({'logs':[log]}), encoding='utf-8')
        return ingest(self.intent_path, run_path, cases_path, self.receipts,
            case_source_url=url or self.base+'/cases?limit=200&offset=0', logs_path=logs_path if log is not None else None)

    def adapter(self):
        return official.OfficialAdapter(self.root/'official', {'experiment_id':'runner-fixture'},
            official.BrowserAssistedFileTransport(self.receipts))

    def receipt(self):
        return self.receipts/(self.intent['intent_id']+'.json')

    def test_publishes_verified_success_and_qualified_public_excerpt(self):
        analyzed = {**self.log_entry, 'source_failure':{
            'phase':'compile','excerpt':'main.c:4: error: broken syntax','reason':'Compiler error at source line',
            'kind':'compiler_diagnostic','location':'main.c:4'}}
        first = self.ingest(analyzed)
        again = self.ingest(analyzed)
        self.assertEqual(first, again)
        observation = self.adapter().recover(self.intent['intent_id'])
        passed, failed = observation['feedback']
        self.assertEqual(passed['status'], 'passed')
        self.assertEqual(passed['platform_attempt'], 1)
        self.assertEqual(passed['attempt'], 2)
        self.assertTrue(failed['actionable'])
        self.assertEqual(failed['log']['completeness'], 'public_excerpt')
        self.assertEqual(Path(failed['log']['path']).read_bytes(), self.log.read_bytes())
        archived = json.loads(self.receipt().read_bytes())['observation']
        self.assertEqual(Path(archived['run']['path']).read_bytes(), (self.root/'raw-run.json').read_bytes())
        self.assertEqual(Path(archived['cases']['path']).read_bytes(), (self.root/'raw-cases.json').read_bytes())

    def test_incomplete_success_and_unclassified_failure_remain_unproven(self):
        self.cases['cases'][0]['steps'][1]['status'] = 'not_reached'
        self.ingest(self.log_entry)
        observed = self.adapter().recover(self.intent['intent_id'])
        self.assertEqual(observed['case_observation_errors'], {'case-a':'feedback_success_evidence_required'})
        self.assertEqual(observed['feedback'][0]['raw_status'], 'failed')
        self.assertEqual(observed['feedback'][0]['category'], 'undetermined')
        self.assertFalse(observed['feedback'][0]['actionable'])
        self.assertEqual(observed['feedback'][0]['log']['completeness'], 'public_excerpt')

    def test_rejects_wrong_bundle_case_set_endpoint_and_log(self):
        for key, value in (('sha256', 'f'*64), ('size_bytes', 333)):
            with self.subTest(key=key):
                old = self.run['bundle'][key]
                self.run['bundle'][key] = value
                with self.assertRaisesRegex(ValueError, 'browser_bundle_identity_mismatch'):
                    self.ingest()
                self.run['bundle'][key] = old
        self.cases['cases'][1]['case_id'] = 'case-a'
        with self.assertRaisesRegex(ValueError, 'browser_case_set_mismatch'):
            self.ingest()
        self.cases['cases'][1]['case_id'] = 'case-b'
        with self.assertRaisesRegex(ValueError, 'official_evidence_url_required'):
            self.ingest(url=self.base.replace(self.task, 'DV-20261106T134232Z-00000000')+'/cases?limit=200&offset=0')
        with self.assertRaisesRegex(ValueError, 'browser_log_identity_mismatch'):
            self.ingest({**self.log_entry, 'sha256':'f'*64})
        with self.assertRaisesRegex(ValueError, 'official_evidence_url_required'):
            self.ingest({**self.log_entry, 'source_url':self.log_entry['source_url'].replace('case-b','case-a')})
        with self.assertRaisesRegex(ValueError, 'browser_source_failure_evidence_invalid'):
            self.ingest({**self.log_entry, 'source_failure':dict(
                phase='compile',excerpt='fabricated main.c:4',reason='claimed diagnosis',kind='compiler_diagnostic',location='main.c:4')})
        self.assertFalse(self.receipt().exists())

    def test_identity_and_terminal_regression_cannot_replace_receipt(self):
        self.ingest(self.log_entry)
        before = self.receipt().read_bytes()
        self.cases['cases'][1]['status'] = 'building'
        with self.assertRaisesRegex(ValueError, 'browser_terminal_case_changed'):
            self.ingest()
        self.assertEqual(self.receipt().read_bytes(), before)
        self.cases['cases'][1]['status'] = 'failed'
        self.ingest()
        kept = json.loads(self.receipt().read_bytes())['cases'][1]['log']
        self.assertEqual(Path(kept['path']).read_bytes(), self.log.read_bytes())
        self.intent['candidates'][0]['candidate_sha256'] = 'e'*64
        official._write(self.intent_path, self.intent)
        with self.assertRaisesRegex(ValueError, 'browser_intent_identity_mismatch'):
            self.ingest()
