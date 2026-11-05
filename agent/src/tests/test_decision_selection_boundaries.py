"""Independent offline selection boundaries and real source permission checks."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from src.common import AgentError, digest, json_bytes
from src.evidence_context import EvidenceContext
from src.hypothesis_ledger import HypothesisLedger
from src.inquiry_state import InquiryState
from src.source_tools import SourceTools


TEMP_ROOT = Path('D:/竞赛/build-bench/tmp')


class DecisionSelectionBoundaryTests(unittest.TestCase):
    def test_real_source_receipts_without_end_offset_survive_native_projection_and_fallback(self):
        tools, _ = self.tools()
        for action, receipt in [('read_file', tools.read_file('input/value.c')),
                                ('read_lines', tools.read_lines('input/value.c', start=1, count=1))]:
            self.assertNotIn('end_offset', receipt)
            for with_hypothesis in (False, True):
                with self.subTest(action=action, hypothesis=with_hypothesis):
                    context, inquiry, ledger = self.context()
                    evidence_id = self.observe(context, inquiry, receipt)
                    if with_hypothesis:self.hypothesis(ledger, [evidence_id])
                    context.append_group([
                        {'type':'function_call','call_id':'actual','name':action,'arguments':'{}'},
                        {'type':'function_call_output','call_id':'actual','output':json.dumps(receipt)}], [receipt])
                    history, _, visible, _ = self.project(context, inquiry, ledger, 12000, recent=1)
                    self.assertTrue(any(item.get('call_id')=='actual' for item in history))
                    context.restrict_observations(tools, visible)
                    self.assertIn('input/value.c', tools._observed)

    def test_historical_raw_visibility_is_separate_from_current_eligibility(self):
        context, inquiry, ledger = self.context()
        evidence_id, receipt = self.source(context, inquiry, 'input/old.c', 'historical exact raw\n')
        self.hypothesis(ledger, [evidence_id])
        context.append_group([
            {'type':'function_call','call_id':'old','name':'read_file','arguments':'{}'},
            {'type':'function_call_output','call_id':'old','output':json.dumps(receipt)}], [receipt])
        context.invalidate(['input/old.c']);inquiry.invalidate(['input/old.c'])
        _, _, _, stats = self.project(context, inquiry, ledger, 12000, recent=1)
        ref=stats['decision_selection']['references'][0]
        self.assertTrue(ref['historical'])
        self.assertEqual(ref['raw_visibility'], 'visible')
        self.assertEqual(ref['visibility'], 'omitted')

    def context(self):
        inquiry = InquiryState(log_sha256='a' * 64)
        return (EvidenceContext({'failure_log_sha256': inquiry.log_sha256}),
                inquiry, HypothesisLedger(inquiry))

    def source(self, context, inquiry, path, text, issue=None):
        receipt = {'path': path, 'sha256': digest(text.encode()), 'offset': 0,
                   'end_offset': len(text), 'content': text}
        return self.observe(context, inquiry, receipt, issue), receipt

    def observe(self, context, inquiry, receipt, issue=None):
        context.observe('read_file', receipt)
        probe = {'issue_id': issue, 'purpose': 'Distinguish the fixture explanation.',
                 'association': 'explicit' if issue else 'exploratory'}
        return inquiry.observe('read_file', {}, receipt, probe)['evidence_ids'][0]

    def hypothesis(self, ledger, supports, counters=(), status='investigating', claim='Uncertain fixture explanation.'):
        if ledger.inquiry.focus is None:
            issue=ledger.inquiry.open('Current boundary fixture question')['issue_id']
            ledger.inquiry.update(issue,status='evidence_needed',explanation='Inspect the fixture evidence',
                                  evidence_ids=list(supports)+list(counters))
        return ledger.record(claim=claim, status=status, explanation='A model judgment, never a fact.',
                             support_ids=list(supports), counter_ids=list(counters))

    def project(self, context, inquiry, ledger, limit=8000, recent=0, **kwargs):
        state = {'hypotheses': list(ledger.items.values()), 'evidence': inquiry.evidence,
                 'issues': inquiry.issues, 'focus': inquiry.focus,'probe_history':inquiry.probe_history}
        history, visible, stats = context.project(limit, recent, decision_evidence_selection=True,
                                                  decision_state=state, **kwargs)
        self.assertLessEqual(len(json_bytes(history)), limit)
        self.assertEqual(stats['body_history_bytes'], len(json_bytes(history)))
        return history, json.loads(history[0]['content']), visible, stats

    def tools(self):
        temporary = tempfile.TemporaryDirectory(dir=str(TEMP_ROOT))
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        repo = root / 'repo'
        (repo / 'input').mkdir(parents=True)
        path = repo / 'input/value.c'
        path.write_bytes(b'int value = 1;\n')
        return SourceTools(repo, root / 'state'), path

    def test_current_issue_precedes_latest_unrelated_hypothesis_for_every_status(self):
        for status in ('investigating', 'supported', 'contradicted', 'unresolved'):
            with self.subTest(status=status):
                context, inquiry, ledger = self.context()
                active = inquiry.open('Which declaration explains the current error?')['issue_id']
                unrelated = inquiry.open('An unrelated earlier investigation')['issue_id']
                other_id, _ = self.source(context, inquiry, 'input/other.c', 'older unrelated\n', unrelated)
                self.hypothesis(ledger, [other_id], status='supported', claim='Earlier unrelated explanation.')
                focus_id, _ = self.source(context, inquiry, 'input/focus.c', 'current causal declaration\n', active)
                current = self.hypothesis(ledger, [focus_id], [focus_id], status=status)
                latest_id, _ = self.source(context, inquiry, 'input/latest.c', 'newest unrelated\n', unrelated)
                self.hypothesis(ledger, [latest_id], status='supported', claim='Latest unrelated explanation.')
                inquiry.focus = active
                _, data, _, stats = self.project(context, inquiry, ledger, 3500)
                # A single shared supporting/counter reference keeps the focus
                # rank, but v2 conservatively falls back when no joint raw basis
                # can be prioritized. It must still remain actually visible.
                self.assertIn('input/focus.c',[r['path'] for r in data['source_evidence']])
                self.assertEqual(stats['decision_selection']['focus_hypotheses'][0]['id'], current['id'])

    def test_hidden_reference_regains_permission_only_after_exact_raw_is_projected(self):
        tools, _ = self.tools()
        context, inquiry, ledger = self.context()
        receipt = tools.read_file('input/value.c')
        evidence_id = self.observe(context, inquiry, receipt)
        self.hypothesis(ledger, [evidence_id])
        context.sources.clear()
        context.restrict_observations(tools, [])
        inquiry.sync_visibility(tools._observed, set())
        _, _, visible, stats = self.project(context, inquiry, ledger)
        context.restrict_observations(tools, visible)
        inquiry.sync_visibility(tools._observed, set())
        self.assertNotIn('input/value.c', tools._observed)
        self.assertFalse(inquiry.evidence[evidence_id]['visible'])
        self.assertEqual(stats['decision_selection']['references'][0]['visibility'], 'omitted')

        # A claimed hash with changed text never reestablishes read permission.
        context.observe('read_file', {**receipt, 'content': receipt['content'].replace('1', '9')})
        _, _, visible, _ = self.project(context, inquiry, ledger)
        context.restrict_observations(tools, visible)
        inquiry.sync_visibility(tools._observed, set())
        self.assertNotIn('input/value.c', tools._observed)
        self.assertFalse(inquiry.evidence[evidence_id]['visible'])

        context.invalidate(['input/value.c'])
        context.observe('read_file', receipt)
        _, _, visible, _ = self.project(context, inquiry, ledger)
        context.restrict_observations(tools, visible)
        inquiry.sync_visibility(tools._observed, set())
        self.assertTrue(inquiry.evidence[evidence_id]['visible'])
        tools.validate_edits([{'kind': 'edit', 'path': 'input/value.c',
            'expected_sha256': receipt['sha256'], 'old_text': 'value = 1', 'new_text': 'value = 2',
            'reason': 'Change the exact currently visible source.'}])

    def test_committed_edit_and_invalidation_never_restore_old_group_authority(self):
        tools, path = self.tools()
        context, inquiry, ledger = self.context()
        receipt = tools.read_file('input/value.c')
        evidence_id = self.observe(context, inquiry, receipt)
        self.hypothesis(ledger, [evidence_id])
        group = [{'type': 'function_call', 'call_id': 'old-read', 'name': 'read_file',
                  'arguments': json.dumps({'path': 'input/value.c'})},
                 {'type': 'function_call_output', 'call_id': 'old-read', 'output': json.dumps(receipt)}]
        context.append_group(group, [receipt])
        tools.apply_edits([{'kind': 'edit', 'path': 'input/value.c', 'expected_sha256': receipt['sha256'],
            'old_text': 'value = 1', 'new_text': 'value = 2', 'reason': 'Fix the observed constant.'}])
        context.invalidate(['input/value.c'])
        inquiry.invalidate(['input/value.c'])
        history, _, visible, stats = self.project(context, inquiry, ledger, recent=1)
        self.assertTrue(any(item.get('call_id') == 'old-read' for item in history))
        context.restrict_observations(tools, visible)
        inquiry.sync_visibility(tools._observed, set())
        self.assertEqual(path.read_bytes(), b'int value = 2;\n')
        self.assertNotIn('input/value.c', tools._observed)
        self.assertTrue(inquiry.evidence[evidence_id]['stale'])
        self.assertFalse(inquiry.evidence[evidence_id]['visible'])
        self.assertNotEqual(stats['decision_selection']['references'][0]['visibility'], 'visible')
        with self.assertRaises(AgentError):
            tools.validate_edits([{'kind': 'edit', 'path': 'input/value.c',
                'expected_sha256': digest(path.read_bytes()), 'old_text': 'value = 2', 'new_text': 'value = 3',
                'reason': 'This must fail until current source is read.'}])

    def test_long_chinese_paths_and_json_escaping_fit_actual_nested_serialization(self):
        context, inquiry, ledger = self.context()
        path = 'input/' + ('很长的目录\\"' * 65) + '/源文件.c'
        content = '中文\\"\n\t\x01' * 1200
        source_id, receipt = self.source(context, inquiry, path, content)
        self.hypothesis(ledger, [source_id])
        self.source(context, inquiry, 'input/small.c', 'small complete filler\n')
        for limit in (1200, 2048, 3000, 6000, 16000, 32000):
            with self.subTest(limit=limit):
                _, data, visible, _ = self.project(context, inquiry, ledger, limit)
                for ref in visible:
                    if ref['path'] == path:
                        self.assertEqual(ref['content'], content[ref['offset']:ref['end_offset']])
                        self.assertEqual(ref['sha256'], receipt['sha256'])
                self.assertTrue(visible or data['omitted_source_ranges'])

    def test_large_support_cannot_starve_small_counter_and_usable_filler(self):
        context, inquiry, ledger = self.context()
        support_id, _ = self.source(context, inquiry, 'input/large-support.c', '大段支持材料\n' * 8000)
        counter_id, counter = self.source(context, inquiry, 'input/counter.c', 'if (opposite_case) reject();\n')
        self.hypothesis(ledger, [support_id], [counter_id], status='supported')
        self.source(context, inquiry, 'input/filler.c', 'small independent complete fact\n')
        _, data, visible, stats = self.project(context, inquiry, ledger, 4800)
        self.assertIn(counter, data['source_evidence'])
        self.assertIn('input/filler.c', [ref['path'] for ref in visible])
        audit = {ref['id']: ref for ref in stats['decision_selection']['references']}
        self.assertEqual(audit[counter_id]['visibility'], 'visible')
        self.assertIn(audit[support_id]['visibility'], ('partial', 'omitted'))
        self.assertGreater(data['omitted_source_ranges'], 0)

    def test_native_groups_are_indivisible_and_deduplicate_covered_source_and_log(self):
        context, inquiry, ledger = self.context()
        source_id, receipt = self.source(context, inquiry, 'input/native.c', 'unique_native_source();\n')
        log = {'lines': [{'line': 9, 'text': 'unique_native_diagnostic'}]}
        context.observe('search_log', log)
        log_id = inquiry.observe('search_log', {}, log)['evidence_ids'][0]
        self.hypothesis(ledger, [source_id, log_id])
        items = [{'type': 'function_call', 'call_id': 'native-source', 'name': 'read_file', 'arguments': '{}'},
                 {'type': 'function_call', 'call_id': 'native-log', 'name': 'search_log', 'arguments': '{}'},
                 {'type': 'function_call_output', 'call_id': 'native-source', 'output': json.dumps(receipt)},
                 {'type': 'function_call_output', 'call_id': 'native-log', 'output': json.dumps(log)}]
        context.append_group(items, [receipt, log])
        included = False
        for limit in (2200, 4500, 10000):
            with self.subTest(limit=limit):
                history, data, visible, _ = self.project(context, inquiry, ledger, limit, recent=1)
                present = [item in history for item in items]
                self.assertIn(present, ([False] * len(items), [True] * len(items)))
                calls = {item['call_id'] for item in history if item.get('type') == 'function_call'}
                outputs = {item['call_id'] for item in history if item.get('type') == 'function_call_output'}
                self.assertEqual(calls, outputs)
                if all(present):
                    included = True
                    self.assertEqual(data['source_evidence'], [])
                    self.assertEqual(data['log_evidence'], [])
                    self.assertEqual(len(visible), 1)
                    self.assertEqual(context.visible_log_lines(history), {9})
        self.assertTrue(included, 'The generous fixture budget must actually include the complete group.')

    def test_current_issue_related_old_reason_precedes_latest_unrelated_reason_in_original_quota(self):
        context, inquiry, ledger = self.context()
        active = inquiry.open('Current error to explain')['issue_id']
        unrelated = inquiry.open('Unrelated question')['issue_id']
        active_id, _ = self.source(context, inquiry, 'input/current.c', 'current source\n', active)
        current = self.hypothesis(ledger, [active_id])
        other_id, _ = self.source(context, inquiry, 'input/other.c', 'other source\n', unrelated)
        other = self.hypothesis(ledger, [other_id], status='supported')
        inquiry.focus = active
        context.set_candidate({'candidate_sha256': 'b' * 64, 'modified_paths': [], 'changes': [], 'diff': ''})

        def transaction(identity, hypothesis, path, reason):
            return {'transaction_id': identity, 'before_candidate_sha256': 'c' * 64,
                'candidate_sha256': 'b' * 64, 'status': 'committed', 'hypothesis_ids': [hypothesis],
                'hypothesis_snapshots': [], 'paths': [path],
                'edits': [{'path': path, 'kind': 'edit', 'reason': reason}], 'basis': [], 'knowledge_refs': [],
                'association': 'source_overlap_not_causal_proof', 'evidence_scope': 'historical_pre_edit',
                'grants_source_observation': False, 'target_validation': 'not_run', 'root_cause_verified': False}

        old = transaction('tx-current-old', current['id'], 'input/current.c', 'Complete current decision reason.')
        newest = transaction('tx-unrelated-new', other['id'], 'input/other.c', 'Complete unrelated newer reason.')
        patch_history = {'records': [old, newest], 'omitted_records': 0, 'legacy_records': 0}
        original = deepcopy(patch_history)
        _, _, legacy_stats = context.project(24000, 0, patch_history=patch_history)
        _, data, _, stats = self.project(context, inquiry, ledger, 24000, patch_history=patch_history)
        records = data['candidate_overview']['edit_history']['records']
        self.assertEqual(records[0]['transaction_id'], 'tx-current-old')
        self.assertEqual(records[0]['edits'][0]['reason'], old['edits'][0]['reason'])
        self.assertFalse(records[0]['grants_source_observation'])
        self.assertLessEqual(stats['candidate_slot_bytes'], legacy_stats['candidate_slot_bytes'])
        self.assertLessEqual(stats['candidate_slot_bytes'], 4096)
        self.assertEqual(patch_history, original)
