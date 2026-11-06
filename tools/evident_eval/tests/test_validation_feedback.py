import copy
import hashlib
import pathlib
import tempfile
import unittest
from tools.evident_eval import validation_feedback as feedback


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.log = self.root/'build.log'; self.log.write_text('compile src/main.c\nsrc/main.c:7: error: unknown name x\n', encoding='utf-8')
        self.request = dict(experiment_id='fixture', case_id='c1', round=1,
            candidate_sha256='a'*64, original_sha256='b'*64, bundle_sha256='c'*64,
            task_id='task-1', route='official')
        self.raw = dict(raw_status='build_failed', phase='compile', category='source_failure',
            log=dict(path=str(self.log), bytes=self.log.stat().st_size,
                sha256=hashlib.sha256(self.log.read_bytes()).hexdigest(), completeness='public_excerpt'),
            evidence_context=dict(excerpt='src/main.c:7: error: unknown name x', reason='compiler diagnostic at source location'),
            structured_evidence=dict(kind='compiler_diagnostic', source='official', location='src/main.c:7', phase='compile'))

    def validate(self, raw=None):
        return feedback.validate_feedback(self.request, feedback.normalize_feedback(self.request, raw or self.raw), [self.root])

    def test_explicit_public_excerpt_allows_repair(self):
        value=self.validate()
        self.assertTrue(value['actionable']); self.assertEqual(value['log']['completeness'], 'public_excerpt')

    def test_keyword_alone_does_not_diagnose_source_failure(self):
        raw=copy.deepcopy(self.raw); raw.pop('structured_evidence')
        self.assertFalse(self.validate(raw)['actionable'])

    def test_unknown_completeness_missing_context_and_missing_log_block_repair(self):
        for key,value in [('log',None),('evidence_context',{}),('structured_evidence',{})]:
            raw=copy.deepcopy(self.raw);raw[key]=value
            self.assertFalse(self.validate(raw)['actionable'])
        raw=copy.deepcopy(self.raw);raw['log']['completeness']='unknown'
        self.assertFalse(self.validate(raw)['actionable'])

    def test_mismatch_and_log_tampering_rejected(self):
        for key in self.request:
            value=feedback.normalize_feedback(self.request,self.raw);value[key]='wrong'
            with self.assertRaises(ValueError): feedback.validate_feedback(self.request,value,[self.root])
        self.log.write_text('changed')
        with self.assertRaises(ValueError): self.validate()

    def test_path_escape_and_excerpt_not_in_log_rejected(self):
        with self.assertRaises(ValueError): feedback.validate_feedback(self.request,feedback.normalize_feedback(self.request,self.raw),[self.root/'other'])
        raw=copy.deepcopy(self.raw); raw['evidence_context']['excerpt']='invented error'
        with self.assertRaises(ValueError): self.validate(raw)

    def test_raw_status_preserved_timeout_not_source_and_success_not_overridden(self):
        for status in ('queued','running','system_error','cancelled','timeout','unknown','invalid_worktree'):
            raw={**self.raw,'raw_status':status}
            value=self.validate(raw)
            self.assertEqual(value['raw_status'],status);self.assertFalse(value['actionable'])
        value=self.validate({**self.raw,'raw_status':'succeeded','local_quality':'failed','artifact_evidence':{'task_id':'task-1','candidate_sha256':'a'*64,'verified':True}})
        self.assertEqual(value['category'],'passed');self.assertEqual(value['status'],'passed')

    def test_official_preparation_and_build_statuses_are_waiting(self):
        for status in ('preparing', 'canonicalizing', 'building'):
            with self.subTest(status=status):
                value = self.validate({**self.raw, 'raw_status': status})
                self.assertEqual(value['raw_status'], status)
                self.assertEqual(value['status'], 'waiting')
                self.assertEqual(value['category'], 'undetermined')
                self.assertFalse(value['actionable'])

    def test_infrastructure_and_invalid_patch_are_separate_blockers(self):
        for status, category in (('infrastructure_error', 'environment_blocked'), ('invalid_patch', 'runner_blocked')):
            with self.subTest(status=status):
                value = self.validate({**self.raw, 'raw_status': status})
                self.assertEqual(value['raw_status'], status)
                self.assertEqual(value['status'], 'blocked')
                self.assertEqual(value['category'], category)
                self.assertFalse(value['actionable'])

    def test_saved_v1_feedback_keeps_its_original_status_mapping(self):
        saved = self.validate({**self.raw, 'raw_status': 'preparing'})
        saved.update(mapping_version='validation-status-v1', status='unknown')
        self.assertEqual(feedback.validate_feedback(self.request, saved, [self.root])['status'], 'unknown')
        saved['status'] = 'waiting'
        with self.assertRaisesRegex(ValueError, 'feedback_status_mapping_changed'):
            feedback.validate_feedback(self.request, saved, [self.root])

    def test_missing_success_evidence_rejected(self):
        with self.assertRaises(ValueError): self.validate({**self.raw,'raw_status':'succeeded'})
    def test_structured_location_must_be_in_excerpt_and_phase_known(self):
        for change in ({'location':'different.c:99'}, {'phase':'unknown'}):
            raw=copy.deepcopy(self.raw);raw['structured_evidence'].update(change)
            if 'phase' in change: raw['phase']='unknown'
            self.assertFalse(self.validate(raw)['actionable'])
    def test_local_success_requires_complete_checks_and_bound_environment(self):
        request={key:value for key,value in self.request.items() if key!='bundle_sha256'};request['route']='local'
        raw={'raw_status':'succeeded','artifact_evidence':{'verified':True,'task_id':'task-1','candidate_sha256':'a'*64}}
        for flags in ({},{'complete_build':True},{'complete_build':True,'required_checks_passed':True}):
            with self.assertRaises(ValueError): feedback.validate_feedback(request,feedback.normalize_feedback(request,{**raw,**flags}),[self.root])
        raw.update(complete_build=True,required_checks_passed=True,environment_bound=True)
        self.assertEqual(feedback.validate_feedback(request,feedback.normalize_feedback(request,raw),[self.root])['status'],'passed')

    def test_relative_log_path_and_parent_symlink_rejected(self):
        raw=copy.deepcopy(self.raw);raw['log']['path']='relative.log'
        with self.assertRaises(ValueError):self.validate(raw)
        parent=self.root/'alias'
        try:parent.symlink_to(self.root,target_is_directory=True)
        except OSError:self.skipTest('directory symlinks unavailable')
        raw['log']['path']=str(parent/'build.log')
        with self.assertRaises(ValueError):self.validate(raw)
