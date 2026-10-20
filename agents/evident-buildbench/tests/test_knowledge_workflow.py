"""Controller-level guarantees, exercising real corpora, files and budget ledger."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import Ledger
from src.controller import AutoRepairClient
from src.history import BuildHistory
from src.provider import Provider
from test_controller import Sequence, call, response
from test_history import workspace, LIBRARY_HASH


class Workflow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ctx = workspace(Path(self.temp.name))
        self.ctx.log.write_text('error: __riscv_xlen -march -mabi\n_libexecdir tmpfiles.d fail2ban.conf\n', encoding='utf-8')
        (self.ctx.repo / 'main.c').write_bytes(b'int main(void) { return 1; }\n')
        self.env = patch.dict('os.environ', {'EVIDENT_HISTORY_MODE': 'enriched', 'EVIDENT_HISTORY_METHODS': 'show',
                                            'EVIDENT_KNOWLEDGE': 'on', 'EVIDENT_KNOWLEDGE_LOCAL_CASES': 'off'})
        self.env.start(); self.addCleanup(self.env.stop)

    def edit(self, ids=(), reason='Current source and error evidence justify this minimal edit.'):
        return {'file_path': 'main.c', 'new_content': 'int main(void) { return 0; }\n',
                'expected_hash': hashlib.sha256(b'int main(void) { return 1; }\n').hexdigest(),
                'knowledge_ids': list(ids), 'knowledge_reason': reason}

    def test_direct_edit_cannot_bypass_model_visible_preflight(self):
        client = AutoRepairClient(self.ctx, Sequence([]))
        value = client.dispatch('modify_file_tool', json.dumps(self.edit()))
        self.assertEqual(value.get('error'), 'knowledge_preflight_required')
        self.assertIn('return 1;', (self.ctx.repo / 'main.c').read_text())

    def test_controller_queries_both_libraries_before_first_model_edit(self):
        provider = Sequence([response(call('modify_file_tool', self.edit(), 'edit')),
                             response(call('finish', {'summary': 'candidate only'}, 'done'))])
        client = AutoRepairClient(self.ctx, provider)
        result = client.run()
        initial = json.loads(provider.requests[0][1]['content'])['knowledge_preflight']
        self.assertEqual(initial['architecture']['status'], 'matched')
        self.assertEqual(initial['history']['status'], 'matched')
        self.assertEqual(initial['log_sha256'], hashlib.sha256(self.ctx.log.read_bytes()).hexdigest())
        tools = [e['tool'] for e in client.events if 'tool' in e]
        self.assertLess(tools.index('arch_knowledge_search_tool'), tools.index('modify_file_tool'))
        self.assertLess(tools.index('history_case_tool'), tools.index('modify_file_tool'))
        self.assertEqual(result['candidate_status'], 'modified')

    def test_adoption_is_bound_to_actual_file_diff_and_immutable_library(self):
        seen = {}
        class Adopting:
            def request(inner, items, tools, stage, force=None):
                if not seen:
                    preflight = json.loads(items[1]['content'])['knowledge_preflight']
                    seen['hit'] = preflight['history']['matches'][0]
                    return response(call('modify_file_tool', self.edit([seen['hit']['id']], 'Apply the matching packaging-path diagnosis.')))
                return response(call('finish', {'summary': 'unverified candidate'}))
        client = AutoRepairClient(self.ctx, Adopting())
        client.run()
        edit = next(h for h in client.state.history if 'edit' in h)['edit']
        self.assertEqual(edit['knowledge_usage']['references'][0]['id'], seen['hit']['id'])
        self.assertEqual(edit['knowledge_usage']['references'][0]['library_sha256'], LIBRARY_HASH)
        self.assertIn('-int main(void) { return 1; }', edit['diff'])
        self.assertEqual(edit['after_hash'], hashlib.sha256((self.ctx.repo / 'main.c').read_bytes()).hexdigest())
        self.assertIn('packaging-path', edit['knowledge_usage']['reason'])

    def test_fabricated_adoption_is_rejected_before_writing(self):
        provider = Sequence([response(call('modify_file_tool', self.edit(['invented-case']))),
                             response(call('finish', {'summary': 'no safe edit'}))])
        client = AutoRepairClient(self.ctx, provider)
        result = client.run()
        self.assertEqual(result['candidate_status'], 'unchanged')
        rejected = next(e['result'] for e in client.events if e.get('tool') == 'modify_file_tool')
        self.assertIn('unknown_or_stale_knowledge_reference', rejected.get('reason', ''))

    def test_disabled_and_unavailable_libraries_allow_source_based_edit_with_status(self):
        for mode in ('off', 'invalid'):
            with self.subTest(mode=mode), patch.dict('os.environ', {'EVIDENT_HISTORY_MODE': mode}):
                (self.ctx.repo / 'main.c').write_bytes(b'int main(void) { return 1; }\n')
                provider = Sequence([response(call('modify_file_tool', self.edit())),
                                     response(call('finish', {'summary': 'source evidence only'}))])
                result = AutoRepairClient(self.ctx, provider).run()
                preflight = json.loads(provider.requests[0][1]['content'])['knowledge_preflight']
                self.assertEqual(preflight['history']['status'], 'disabled' if mode == 'off' else 'unavailable')
                self.assertEqual(result['candidate_status'], 'modified')

    def test_exhausted_budget_preserves_edit_and_still_requests_development_validation(self):
        ledger = Ledger(self.ctx.output / 'ledger', 30)
        calls = []
        def transport(raw):
            calls.append(json.loads(raw))
            ledger.reserve(ledger.summary()['remaining_cny'], 'uncertain-prior-spend')
            value = response(call('modify_file_tool', self.edit()))
            value.pop('usage')  # Unknown usage retains the in-flight reservation too.
            return value
        provider = Provider('offline', ledger, self.ctx.output / 'wire', transport=transport, retries=0)
        self.ctx.mode = 'development'
        validated = []
        def build(candidate):
            validated.append(candidate)
            return {'candidate_hash': candidate, 'status': 'build_failed', 'log_path': str(self.ctx.log)}
        result = AutoRepairClient(self.ctx, provider, feedback_backend=build).run()
        self.assertEqual(result['model_status'], 'budget_exhausted')
        self.assertEqual(result['candidate_status'], 'modified')
        self.assertEqual(result['build_status'], 'build_failed')
        self.assertEqual(validated, [result['candidate_hash']])
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['closure']['reason'], 'model_budget_insufficient')

    def test_low_budget_closes_optional_retrieval_but_allows_edit_and_finish(self):
        ledger = Ledger(self.ctx.output / 'ledger', 30)
        ledger.settle(ledger.reserve('29.7', 'prior'), '29.7', {})
        requests = []
        def transport(raw):
            body = json.loads(raw); requests.append(body)
            names = {t['name'] for t in body['tools']}
            self.assertNotIn('history_case_tool', names)
            self.assertNotIn('history_case_read_tool', names)
            self.assertIn('modify_file_tool', names)
            if len(requests) == 1:
                preflight = json.loads(body['input'][1]['content'])['knowledge_preflight']
                self.assertEqual(preflight['history']['status'], 'budget_closed')
                return response(call('modify_file_tool', self.edit()))
            return response(call('finish', {'summary': 'candidate preserved, unverified'}))
        provider = Provider('offline', ledger, self.ctx.output / 'wire', transport=transport, retries=0)
        result = AutoRepairClient(self.ctx, provider).run()
        self.assertEqual(result['model_status'], 'completed')
        self.assertEqual(result['candidate_status'], 'modified')
        self.assertLessEqual(ledger.summary()['spent_cny'] + ledger.summary()['reserved_cny'], 30)

    def test_new_feedback_requeries_latest_log_and_rejects_old_adoption_ids(self):
        self.ctx.mode = 'development'
        old = {}; provider_requests = []
        fresh_log = self.ctx.output / 'next.log'
        fresh_log.write_text('AttributeError: unittest assertEquals Python 3.13\n', encoding='utf-8')
        class ChangedFailure:
            def request(inner, items, tools, stage, force=None):
                provider_requests.append(items)
                if len(provider_requests) == 1:
                    preflight = json.loads(items[1]['content'])['knowledge_preflight']
                    old['id'] = preflight['history']['matches'][0]['id']
                    return response(call('check_build_result', {}))
                if len(provider_requests) == 2:
                    preflight = json.loads(items[1]['content'])['knowledge_preflight']
                    self.assertIn('assertEquals', preflight['query'])
                    self.assertNotIn('fail2ban.conf', preflight['query'])
                    return response(call('modify_file_tool', self.edit([old['id']])))
                return response(call('finish', {'summary': 'old reference no longer current'}))
        client = AutoRepairClient(self.ctx, ChangedFailure(), max_builds=2, feedback_backend=lambda candidate: {
            'candidate_hash': candidate, 'status': 'build_failed', 'log_path': str(fresh_log)})
        result = client.run()
        self.assertEqual(result['candidate_status'], 'unchanged')
        edit = next(e['result'] for e in client.events if e.get('tool') == 'modify_file_tool')
        self.assertIn('unknown_or_stale_knowledge_reference', edit.get('reason', ''))

    def test_search_and_edit_in_one_response_cannot_adopt_unseen_hits(self):
        self.ctx.log.write_text('zzneverobservedtoken999\n', encoding='utf-8')
        provider = Sequence([response(
            call('history_case_tool', {'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}, 'lookup'),
            call('modify_file_tool', self.edit(['obs-issue-10186-row-21']), 'edit')),
            response(call('finish', {'summary': 'must read the result first'}))])
        result = AutoRepairClient(self.ctx, provider).run()
        self.assertEqual(result['candidate_status'], 'unchanged')

    def test_history_expansion_tool_reaches_next_model_payload(self):
        provider = Sequence([response(call('history_case_read_tool', {
            'record_id': 'obs-issue-10186-row-21', 'library_sha256': LIBRARY_HASH, 'start': 0})),
            response(call('finish', {'summary': 'expanded reference only'}))])
        result = AutoRepairClient(self.ctx, provider).run()
        page = json.loads(provider.requests[1][-1]['output'])
        self.assertEqual(page['status'], 'read')
        self.assertIn('fail2ban', page['content'])
        self.assertEqual(result['build_status'], 'unverified')

    def test_empty_budget_finishes_locally_without_a_model_call_or_success_claim(self):
        ledger = Ledger(self.ctx.output / 'ledger', 30)
        ledger.reserve(30, 'unsettled-prior')
        calls = []
        provider = Provider('offline', ledger, self.ctx.output / 'wire', transport=lambda raw: calls.append(raw), retries=0)
        result = AutoRepairClient(self.ctx, provider).run()
        self.assertEqual(calls, [])
        self.assertEqual(result['model_status'], 'budget_exhausted')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertEqual(result['closure']['origin'], 'controller')
        self.assertTrue((self.ctx.output / 'trajectory.json').is_file())

    def test_closed_retrieval_rejects_a_stale_tool_call_and_still_finishes(self):
        ledger = Ledger(self.ctx.output / 'ledger', 30)
        ledger.settle(ledger.reserve('29.7', 'prior'), '29.7', {})
        calls = []
        def transport(raw):
            calls.append(json.loads(raw))
            if len(calls) == 1:
                return response(call('history_case_tool', {'query_log': 'fail2ban'}))
            prior = json.loads(calls[-1]['input'][-1]['output'])
            self.assertEqual(prior['status'], 'budget_closed')
            return response(call('finish', {'summary': 'retrieval closed'}))
        result = AutoRepairClient(self.ctx, Provider('offline', ledger, self.ctx.output / 'wire', transport=transport, retries=0)).run()
        self.assertEqual(result['model_status'], 'completed')

    def test_request_spend_crossing_threshold_closes_already_returned_lookup(self):
        ledger = Ledger(self.ctx.output / 'ledger', 30)
        ledger.settle(ledger.reserve('29.45', 'prior'), '29.45', {})
        calls = []
        def transport(raw):
            calls.append(json.loads(raw))
            if len(calls) == 1:
                value = response(call('history_case_tool', {'query_log': 'fail2ban'}))
                value['usage'] = {'input_tokens': 10000, 'output_tokens': 16000}
                return value
            self.assertEqual(json.loads(calls[-1]['input'][-1]['output'])['status'], 'budget_closed')
            return response(call('finish', {'summary': 'preserve resources'}))
        client = AutoRepairClient(self.ctx, Provider('offline', ledger, self.ctx.output / 'wire', transport=transport, retries=0))
        result = client.run()
        self.assertEqual(result['model_status'], 'completed')
        model_lookup = next(e['result'] for e in client.events if e.get('tool') == 'history_case_tool' and not e.get('origin'))
        self.assertEqual(model_lookup['status'], 'budget_closed')

    def test_unreadable_package_metadata_does_not_suppress_valid_log_lookup(self):
        provider = Sequence([response(call('finish', {'summary': 'diagnostics still available'}))])
        with patch('src.controller.metadata', side_effect=UnicodeError('unreadable metadata')):
            result = AutoRepairClient(self.ctx, provider).run()
        preflight = json.loads(provider.requests[0][1]['content'])['knowledge_preflight']
        self.assertEqual(result['model_status'], 'completed')
        self.assertEqual(preflight['history']['status'], 'matched')
        self.assertIn('__riscv_xlen', preflight['query'])

    def test_unrelated_broken_metadata_does_not_remove_same_package_exclusion(self):
        (self.ctx.repo / 'debian/control').write_text('Source: fail2ban\n', encoding='utf-8')
        (self.ctx.repo / 'debian/changelog').write_text('fail2ban (1.0) unstable; urgency=low\n', encoding='utf-8')
        (self.ctx.repo / 'debian/source').mkdir()
        (self.ctx.repo / 'debian/source/format').write_bytes(b'\xff')
        provider = Sequence([response(call('finish', {'summary': 'exclusion must survive metadata error'}))])
        client = AutoRepairClient(self.ctx, provider)
        client.run()
        preflight = json.loads(provider.requests[0][1]['content'])['knowledge_preflight']
        self.assertIn('fail2ban', client.initial_history_scope['packages'])
        self.assertNotIn('obs-issue-10186-row-21', [h['id'] for h in preflight['history']['matches']])


class HistoryExpansion(unittest.TestCase):
    def setUp(self):
        self.library = BuildHistory()

    def test_all_long_method_evidence_is_recoverable_with_versioned_pages(self):
        hit = self.library.search('libpython3_8-1_0 3.8.5 python38-base')['matches'][0]
        self.assertTrue(hit.get('truncated'), 'missing method/evidence truncation signal')
        pieces = []; start = 0
        while start is not None:
            page = self.library.read(hit['id'], start, LIBRARY_HASH)
            self.assertEqual(page['status'], 'read')
            self.assertLessEqual(len(page['content']), 4000)
            pieces.append(page['content']); start = page['next_start']
        value = json.loads(''.join(pieces))
        self.assertEqual(len(value['candidate_methods'][0]['evidence'][1]['quote']), 2285)
        self.assertFalse(value['current_repair_verified'])
        self.assertEqual(hashlib.sha256(''.join(pieces).encode()).hexdigest(), page['content_sha256'])

    def test_read_cannot_bypass_package_exclusion_or_method_hiding(self):
        hit = self.library.search('_libexecdir tmpfiles.d fail2ban.conf')['matches'][0]
        excluded = self.library.read(hit['id'], 0, LIBRARY_HASH, packages=['fail2ban'])
        self.assertEqual(excluded['status'], 'unavailable')
        with patch.dict('os.environ', {'EVIDENT_HISTORY_METHODS': 'hide'}):
            page = self.library.read(hit['id'], 0, LIBRARY_HASH)
            self.assertNotIn('succeeded', page['content'].lower())
            self.assertIn('"methods": []', page['content'])
        stale = self.library.read(hit['id'], 0, '0' * 64)
        self.assertEqual(stale['status'], 'unavailable')

    def test_all_alternative_methods_can_be_expanded_and_offsets_are_checked(self):
        parts = []; start = 0
        while start is not None:
            page = self.library.read('obs-issue-13582-row-360', start, LIBRARY_HASH)
            parts.append(page['content']); start = page['next_start']
        value = json.loads(''.join(parts))
        self.assertEqual(len(value['candidate_methods']), 3)
        for offset in (-1, True, 99999999):
            self.assertEqual(self.library.read('obs-issue-13582-row-360', offset, LIBRARY_HASH)['status'], 'unavailable')

