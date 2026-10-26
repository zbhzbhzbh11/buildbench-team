import hashlib
import json
import unittest

import test_controller as fixture
from test_controller import Sequence, call, response
from test_knowledge import record, resource
from src.controller import AutoRepairClient
from src.file_tools import tree_hash
from src.knowledge import KnowledgeIndex


class EditEvidenceUpdate(unittest.TestCase):
    setUp = fixture.Controller.setUp

    def prepare(self, provider, enabled=True):
        client = AutoRepairClient(self.ctx, provider, delivery_policy='after_delivery', knowledge_enabled=enabled)
        client.dispatch('get_structure_of_files', json.dumps({'path': '.'}))
        if enabled:
            client.knowledge_index = KnowledgeIndex(resource(self.root/'knowledge', [
                record('ref', 'target_api', 'target_api reference body must not be reinjected in an edit summary')]))
            client.dispatch('arch_knowledge_search_tool', json.dumps({'query': 'target_api'}))
        return client

    def edit(self, partial, old=b'old\n', new='new\n', cid='edit'):
        if partial:
            return call('replace_text_tool', {'file_path': 'README', 'expected_hash': hashlib.sha256(old).hexdigest(),
                        'old_text': old.decode().strip(), 'new_text': new.strip()}, cid)
        return call('modify_file_tool', {'file_path': 'README', 'expected_hash': hashlib.sha256(old).hexdigest(),
                    'new_content': new}, cid)

    def tool_output(self, request, cid):
        return json.loads(next(x['output'] for x in request if x.get('call_id') == cid and x.get('type') == 'function_call_output'))

    def test_changed_whole_and_partial_edits_send_actual_state_in_next_request_with_knowledge_on_or_off(self):
        for partial in (False, True):
            for enabled in (False, True):
                with self.subTest(partial=partial, knowledge_enabled=enabled):
                    (self.ctx.repo/'README').write_bytes(b'old\n')
                    provider = Sequence([response(self.edit(partial)), response(call('finish', {'summary': 'unverified'}, 'end'))])
                    client = self.prepare(provider, enabled)
                    prior_hash = client.initial_hash
                    prior_feedback = json.loads(json.dumps(client.state.feedback))
                    result = client.run()
                    output = self.tool_output(provider.requests[1], 'edit')
                    update = output['evidence_update']
                    self.assertEqual(update['candidate_hash'], tree_hash(self.ctx.repo))
                    self.assertNotEqual(update['candidate_hash'], prior_hash)
                    self.assertEqual(update['current_build_status'], 'unverified')
                    self.assertEqual(update['latest_feedback']['candidate_hash'], prior_hash)
                    self.assertEqual(update['latest_feedback']['status'], 'build_failed')
                    self.assertEqual(update['latest_feedback']['evidence_scope'], 'other_candidate')
                    self.assertEqual(update['latest_feedback']['log_sha256'], prior_feedback['excerpt']['sha256'])
                    self.assertTrue(update['findings_invalidated'])
                    self.assertEqual(update['findings_invalidated_count'], 1)
                    self.assertEqual(update['knowledge_reference_count'], int(enabled))
                    self.assertEqual(update['knowledge_applicability_recheck_required'], enabled)
                    self.assertNotIn('history', update)
                    self.assertNotIn('reference body', json.dumps(update))
                    self.assertLessEqual(len(json.dumps(update, ensure_ascii=False)), 1200)
                    self.assertEqual(client.state.feedback, prior_feedback)
                    self.assertEqual(len(provider.requests), 2)
                    self.assertEqual(result['build_attempts'], 0)

    def test_failed_and_unchanged_edits_do_not_report_invalidation(self):
        for partial in (False, True):
            for enabled in (False, True):
                with self.subTest(partial=partial, enabled=enabled):
                    provider = Sequence([response(self.edit(partial, new='old\n', cid='noop')),
                        response(call('modify_file_tool', {'file_path': 'README', 'expected_hash': 'stale', 'new_content': 'new\n'}, 'bad')),
                        response(call('finish', {'summary': 'unchanged'}, 'end'))])
                    client = self.prepare(provider, enabled)
                    result = client.run()
                    noop = self.tool_output(provider.requests[1], 'noop')
                    bad = self.tool_output(provider.requests[2], 'bad')
                    self.assertFalse(noop['changed'])
                    self.assertFalse(bad['success'])
                    self.assertNotIn('evidence_update', noop)
                    self.assertNotIn('evidence_update', bad)
                    self.assertTrue(client.state.findings)
                    if enabled:
                        self.assertEqual(client.state.knowledge[0]['applicability_status'], 'unassessed_reference_only')
                    self.assertEqual(result['candidate_status'], 'unchanged')

    def test_restoring_evidenced_candidate_reports_its_actual_build_status(self):
        for enabled in (False, True):
            with self.subTest(knowledge_enabled=enabled):
                (self.ctx.repo/'README').write_bytes(b'old\n')
                provider = Sequence([response(self.edit(False, cid='away')),
                    response(self.edit(True, old=b'new\n', new='old\n', cid='restore')),
                    response(call('finish', {'summary': 'restored, original failure remains'}, 'end'))])
                client = self.prepare(provider, enabled)
                original = client.initial_hash
                client.run()
                away = self.tool_output(provider.requests[1], 'away')['evidence_update']
                restored = self.tool_output(provider.requests[2], 'restore')['evidence_update']
                self.assertEqual(away['current_build_status'], 'unverified')
                self.assertEqual(restored['candidate_hash'], original)
                self.assertEqual(restored['current_build_status'], 'build_failed')
                self.assertEqual(restored['latest_feedback']['evidence_scope'], 'current_candidate')
                self.assertFalse(restored['findings_invalidated'])

    def test_prior_round_feedback_scope_is_preserved_in_edit_output(self):
        provider = Sequence([response(self.edit(True)), response(call('finish', {'summary': 'unverified'}, 'end'))])
        client = self.prepare(provider, False)
        client.state.feedback.update(status='unverified', evidence_scope='prior_round', validator='local_development')
        client.run()
        update = self.tool_output(provider.requests[1], 'edit')['evidence_update']
        self.assertEqual(update['latest_feedback']['evidence_scope'], 'prior_round')
        self.assertEqual(update['latest_feedback']['validator'], 'local_development')
        self.assertEqual(update['current_build_status'], 'unverified')


if __name__ == '__main__':
    unittest.main()
