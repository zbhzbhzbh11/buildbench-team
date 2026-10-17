"""Controller regressions with archived readonly evidence and an offline provider.

The only generated edit is old->new in a synthetic probe file. No historical
candidate edit, finish recommendation, real transport or build is replayed.
"""
import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient


def response(name, args, cid):
    return {'status': 'completed', 'output': [{'type': 'function_call', 'name': name,
        'arguments': json.dumps(args), 'call_id': cid}], 'usage': {'input_tokens': 1, 'output_tokens': 1}}


class OfflineProvider:
    def __init__(self, turns):
        self.turns = iter(turns)
        self.requests = []

    def request(self, items, tools, stage, force=None):
        self.requests.append({'force': force, 'tools': {x['name'] for x in tools}})
        if force:
            return response('finish', {'summary': 'forced honest unresolved closeout'}, 'forced')
        return next(self.turns)


class InvestigationProgress(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        for d in ('input', 'work/repo', 'output'):
            (self.root / d).mkdir(parents=True)
        (self.root / 'input/case.json').write_text(json.dumps({'case_id': 'offline-progress',
            'platform': {'source_arch': 'aarch64', 'target_arch': 'x86_64'}}))
        (self.root / 'input/initial-build.log').write_text('error: synthetic original failure\n')
        self.probe = self.root / 'work/repo/probe'
        self.probe.write_bytes(b'old\n')
        self.ctx = CaseContext.load(self.root)

    def edit(self):
        return response('modify_file_tool', {'file_path': 'probe', 'new_content': 'new\n',
            'expected_hash': hashlib.sha256(b'old\n').hexdigest()}, 'synthetic-edit')

    def finish(self):
        return response('finish', {'summary': 'synthetic candidate, not build verified'}, 'active-finish')

    def replay_archive(self, label):
        fixture = json.loads(pathlib.Path(__file__).with_name('fixtures').joinpath('investigation-v30.json').read_text())
        case = next(c for c in fixture['cases'] if label in c['case_id'])
        results = {}
        turns = []
        for turn in case['turns']:
            outputs = []
            for call in turn['calls']:
                self.assertNotIn(call['name'], ('modify_file_tool', 'apply_edits', 'finish', 'check_build_result'))
                results[(call['name'], call['arguments'])] = call['result']
                outputs.append({'type': 'function_call', 'name': call['name'],
                    'arguments': call['arguments'], 'call_id': call['call_id']})
            turns.append({'status': 'completed', 'output': outputs, 'usage': {'input_tokens': 1, 'output_tokens': 1}})
        provider = OfflineProvider([*turns, self.edit(), self.finish()])
        client = AutoRepairClient(self.ctx, provider, max_rounds=30, stagnation=7)
        dispatch = client.dispatch

        def archived_read(name, raw):
            return results[(name, raw)] if (name, raw) in results else dispatch(name, raw)

        with patch.object(client, 'dispatch', side_effect=archived_read):
            result = client.run()
        self.assertEqual(self.probe.read_bytes(), b'new\n', 'new archived findings must permit the next guarded edit')
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['candidate_status'], 'modified')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertFalse(result['valid_repair'])

    def test_archived_libunwind_new_findings_allow_next_edit(self):
        self.replay_archive('libunwind-')

    def test_archived_raa_path_error_then_new_findings_allow_next_edit(self):
        self.replay_archive('libbpp-raa-')

    def test_archived_cysignals_read_prefix_still_allows_guarded_edit(self):
        self.replay_archive('cysignals-')

    def test_more_than_seven_new_reads_allow_edit_without_increasing_round_limit(self):
        turns = []
        for i in range(9):
            name = 'fact' + str(i)
            (self.probe.parent / name).write_text('distinct evidence ' + str(i))
            turns.append(response('get_file_content_tool', {'file_path': name}, name))
        p = OfflineProvider([*turns, self.edit(), self.finish()])
        r = AutoRepairClient(self.ctx, p, max_rounds=12, stagnation=7).run()
        self.assertEqual(self.probe.read_bytes(), b'new\n')
        self.assertEqual(r['stop_reason'], 'model_finish')

    def test_repeated_reads_still_force_honest_finish(self):
        p = OfflineProvider([response('get_file_content_tool', {'file_path': 'probe'}, 'r'+str(i)) for i in range(20)])
        r = AutoRepairClient(self.ctx, p, max_rounds=20, stagnation=3).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_stagnation')
        self.assertEqual(self.probe.read_bytes(), b'old\n')
        self.assertLessEqual(len(p.requests), 5)

    def test_different_empty_searches_do_not_extend_investigation(self):
        p = OfflineProvider([response('search_files', {'query': 'absent'+str(i), 'path': '.'}, 'r'+str(i)) for i in range(20)])
        r = AutoRepairClient(self.ctx, p, max_rounds=20, stagnation=3).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_stagnation')
        self.assertLessEqual(len(p.requests), 5)

    def test_same_search_hits_under_different_queries_are_not_new_evidence(self):
        self.probe.write_text('needle common\n')
        p = OfflineProvider([response('search_files', {'query': ['needle', 'common', 'needle common'][i % 3], 'path': '.'}, 'r'+str(i)) for i in range(20)])
        r = AutoRepairClient(self.ctx, p, max_rounds=20, stagnation=3).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_stagnation')
        self.assertLessEqual(len(p.requests), 5)

    def test_overlapping_log_ranges_do_not_recount_seen_lines(self):
        (self.root / 'input/initial-build.log').write_text('error: synthetic\ncontext\n')
        p = OfflineProvider([response('read_log', {'start': 1, 'end': 2 if i == 0 else 1}, 'r'+str(i)) for i in range(20)])
        r = AutoRepairClient(self.ctx, p, max_rounds=20, stagnation=3).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_stagnation')
        self.assertLessEqual(len(p.requests), 5)

    def test_repeated_tool_errors_do_not_count_as_evidence(self):
        p = OfflineProvider([response('get_file_content_tool', {'file_path': '../forbidden'+str(i)}, 'r'+str(i)) for i in range(20)])
        r = AutoRepairClient(self.ctx, p, max_rounds=20, stagnation=3).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_stagnation')
        self.assertEqual(len(p.requests), 4)
        self.assertEqual(self.probe.read_bytes(), b'old\n')

    def test_corrected_read_error_then_new_evidence_can_reach_edit(self):
        turns = [response('get_file_content_tool', {'file_path': '/absolute-not-allowed'}, 'bad')]
        for i in range(8):
            name = 'fact' + str(i)
            (self.probe.parent / name).write_text('fact '+str(i))
            turns.append(response('get_file_content_tool', {'file_path': name}, name))
        p = OfflineProvider([*turns, self.edit(), self.finish()])
        r = AutoRepairClient(self.ctx, p, max_rounds=12, stagnation=3).run()
        self.assertEqual(self.probe.read_bytes(), b'new\n')
        self.assertEqual(r['stop_reason'], 'model_finish')

    def test_active_finish_is_not_forced_or_extended(self):
        p = OfflineProvider([self.finish()])
        r = AutoRepairClient(self.ctx, p, max_rounds=30, stagnation=7).run()
        self.assertEqual(r['stop_reason'], 'model_finish')
        self.assertEqual(len(p.requests), 1)
        self.assertEqual(r['candidate_status'], 'unchanged')

    def test_unique_findings_do_not_bypass_total_round_cap(self):
        turns = []
        for i in range(5):
            name = 'fact'+str(i)
            (self.probe.parent / name).write_text(str(i))
            turns.append(response('get_file_content_tool', {'file_path': name}, name))
        p = OfflineProvider(turns)
        r = AutoRepairClient(self.ctx, p, max_rounds=3, stagnation=7).run()
        self.assertEqual(r['stop_reason'], 'forced_finish_round_limit')
        self.assertEqual(len(p.requests), 4)
        self.assertEqual(self.probe.read_bytes(), b'old\n')


if __name__ == '__main__':
    unittest.main()
