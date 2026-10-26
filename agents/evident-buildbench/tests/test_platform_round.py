import hashlib
import json
import unittest
import test_controller as fixture
from test_controller import Sequence, call, response
from src.controller import AutoRepairClient


class PlatformRound(unittest.TestCase):
    setUp = fixture.Controller.setUp
    def client(self, outputs, **kwargs):
        self.ctx.mode = 'development'
        provider = Sequence(outputs)
        client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery',
            feedback_backend=lambda _: self.fail('synchronous build forbidden'), **kwargs)
        return client, provider

    def test_check_then_more_edits_then_normal_finish(self):
        client, provider = self.client([
            response(call('get_file_content_tool', {'file_path':'README'})),
            response(call('modify_file_tool', {'file_path':'README', 'new_content':'new\n',
                'expected_hash':hashlib.sha256(b'old\n').hexdigest()})),
            response(call('check_build_result', {})),
            response(call('modify_file_tool', {'file_path':'README', 'new_content':'final\n',
                'expected_hash':hashlib.sha256(b'new\n').hexdigest()})),
            response(call('finish', {'summary':'delivered, unverified'}))])
        result = client.run()
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['build_attempts'], 0)
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual((self.root/'work/repo/README').read_text(), 'final\n')
        self.assertIn('after delivery', provider.requests[0][0]['content'])
        feedback = [e['result'] for e in client.events if e.get('tool')=='check_build_result'][0]
        self.assertEqual(feedback['reason'], '本轮不可请求构建，验收在交付后进行')

    def test_exact_tool_round_cap_includes_finish(self):
        client, provider = self.client([
            response(call('get_structure_of_files', {'path':'.'})),
            response(call('finish', {'summary':'limit'}))], max_rounds=2)
        self.assertEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 2)

    def test_no_finish_at_limit_is_not_delivery(self):
        client, provider = self.client([
            response(call('get_structure_of_files', {'path':'.'})),
            response(call('get_structure_of_files', {'path':'.'}))], max_rounds=2)
        self.assertNotEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 2)

    def test_unchanged_finish_does_not_start_three_internal_attempts(self):
        client, provider = self.client([response(call('finish', {'summary':'unresolved'}))])
        self.assertEqual(client.run()['model_status'], 'completed')
        self.assertEqual(len(provider.requests), 1)

    def external(self, source='local_development', status='success'):
        from src.file_tools import tree_hash
        previous = {'feedback_source':source, 'status':status, 'dsc_sha256':'delivered-dsc',
                    'quality':{'status':'rejected', 'findings':[{'code':'empty_test_override'}]}}
        if source == 'official_development_validation': previous['task_id'] = 'DV-original'
        self.ctx.raw['external_round'] = {'number':2, 'max_rounds':3, 'case_id':self.ctx.case_id,
            'feedback_source':source, 'round_start_hash':tree_hash(self.ctx.repo),
            'log_sha256':hashlib.sha256(self.ctx.log.read_bytes()).hexdigest(),
            'history':[{'case_id':self.ctx.case_id, 'round':1, 'feedback':previous,
                        'quality':previous['quality']}]}

    def test_local_prior_success_and_quality_failure_do_not_auto_finish_next_round(self):
        self.external()
        client, provider = self.client([
            response(call('get_file_content_tool', {'file_path':'README'})),
            response(call('modify_file_tool', {'file_path':'README', 'new_content':'repair\n',
                'expected_hash':hashlib.sha256(b'old\n').hexdigest()})),
            response(call('finish', {'summary':'quality correction awaits independent acceptance'}))])
        result = client.run()
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(len(provider.requests), 3)
        initial = provider.requests[0][1]['content']
        self.assertIn('local_development', initial)
        self.assertNotIn('official_development_validation', initial)
        self.assertEqual(client.state.feedback['status'], 'unverified')
        self.assertEqual(client.state.feedback['evidence_scope'], 'prior_round')
        self.assertEqual(client.state.history[0]['feedback']['status'], 'success')

    def test_official_default_keeps_existing_failure_attribution(self):
        self.external('official_development_validation', 'build_failed')
        del self.ctx.raw['external_round']['feedback_source']
        client, _ = self.client([response(call('finish', {'summary':'official failure candidate'}))])
        self.assertEqual(client.run()['stop_reason'], 'model_finish')
        self.assertEqual(client.state.feedback['validator'], 'official_development_validation')
        self.assertEqual(client.state.feedback['task_id'], 'DV-original')

    def test_external_unknown_or_mixed_source_is_rejected(self):
        self.external('invented')
        with self.assertRaises(ValueError): self.client([])

    def quality_input(self):
        self.external()
        log=self.root/'input/independent-quality.log'; log.write_text('ASSERT feature == 1 FAILED: actual 2\n')
        review={'status':'rejected','conclusion':'feature returns 2 instead of required 1',
                'reproduction':{'command':['python3','quality_probe.py'],'result':'failed'}}
        external=self.ctx.raw['external_round']; external['history'][-1]['quality_review']=review
        payload={'schema':'evident-independent-quality-input-v1','feedback_source':'local_development',
            'case_id':self.ctx.case_id,'round':2,'prior_round':1,'candidate_hash':external['round_start_hash'],
            'dsc_sha256':'delivered-dsc','review':review,'log_path':'input/independent-quality.log',
            'log_sha256':hashlib.sha256(log.read_bytes()).hexdigest(),'log_complete':True,
            'log_excerpt':'1: ASSERT feature == 1 FAILED: actual 2'}
        path=self.root/'input/independent-quality-feedback.json'; path.write_text(json.dumps(payload))
        external['quality_feedback_ref']={'path':'input/independent-quality-feedback.json',
                                        'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        (self.root/'input/case.json').write_text(json.dumps(self.ctx.raw))
        return log

    def test_local_round_two_wire_contains_independent_quality_reason_and_real_build_success(self):
        from src.case_adapter import CaseContext
        from src.provider import Provider
        from src.budget import Ledger
        self.quality_input(); self.ctx=CaseContext.load(self.root,'development')
        requests=[]; outputs=iter([response(call('get_file_content_tool',{'file_path':'README'})),
                                   response(call('finish',{'summary':'candidate needs quality correction'}))])
        def transport(raw): requests.append(json.loads(raw)); return next(outputs)
        provider=Provider('offline-fixture',Ledger(self.root/'offline-ledger.json',1),self.root/'wire',transport=transport)
        client=AutoRepairClient(self.ctx,provider,delivery_policy='after_delivery')
        self.assertEqual(client.run()['stop_reason'],'model_finish')
        wire=json.loads(requests[0]['input'][1]['content'])
        self.assertIn('ASSERT feature == 1 FAILED: actual 2',wire['external_round']['quality_feedback']['log_excerpt'])
        self.assertEqual(wire['external_round']['quality_feedback']['review']['reproduction']['command'],
                         ['python3','quality_probe.py'])
        self.assertEqual(wire['evidence']['history'][0]['feedback']['status'],'success')
        self.assertEqual(wire['evidence']['history'],self.ctx.raw['external_round']['history'])
        self.assertNotIn('history',wire['external_round'])
        self.assertEqual(wire['evidence']['current_build_status'],'unverified')
        self.assertNotIn('official_development_validation',requests[0]['input'][1]['content'])

    def test_independent_quality_log_tampering_is_rejected_before_controller(self):
        from src.case_adapter import CaseContext
        log=self.quality_input(); log.write_text('changed quality evidence')
        with self.assertRaisesRegex(ValueError,'quality_evidence_identity'):
            CaseContext.load(self.root,'development')
        self.external()
        self.ctx.raw['external_round']['history'][0]['feedback']['feedback_source'] = 'official_development_validation'
        with self.assertRaises(ValueError): self.client([])
