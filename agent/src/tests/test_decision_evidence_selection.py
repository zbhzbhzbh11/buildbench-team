"""Offline mechanism fixtures: critical evidence is labelled before selection."""
import json
import unittest
from copy import deepcopy
from src.common import digest, json_bytes
from src.evidence_context import EvidenceContext
from src.inquiry_state import InquiryState
from src.hypothesis_ledger import HypothesisLedger


def fixture():
    inquiry = InquiryState(log_sha256='a' * 64)
    ledger = HypothesisLedger(inquiry)
    issue = inquiry.open('Current evidence-selection fixture question')['issue_id']
    context = EvidenceContext({'failure_log_sha256': inquiry.log_sha256})
    ids = []
    for path, text in [('input/early.c', 'int supported = 1;\n'),
                       ('input/counter.c', 'int counterexample = 1;\n')]:
        ref = {'path': path, 'sha256': digest(text.encode()), 'offset': 0, 'content': text}
        context.observe('read_file', ref)
        ids.append(inquiry.observe('read_file', {}, ref,
            {'issue_id':issue,'purpose':'Compare the actual source','association':'explicit'})['evidence_ids'][0])
    log = {'lines': [{'line': 99, 'text': 'error: missing symbol'}]}
    context.observe('search_log', log)
    log_id = inquiry.observe('search_log', {}, log,
        {'issue_id':issue,'purpose':'Compare the actual diagnostic','association':'explicit'})['evidence_ids'][0]
    ledger.record(claim='An intentionally uncertain explanation', status='supported',
                  explanation='Model judgment, not fact.', support_ids=[ids[0], log_id],
                  counter_ids=[ids[1]], gaps=['Check the actual link condition.'])
    for n in range(12):
        text = ('unrelated recent source %s ' % n) * 300
        context.observe('read_file', {'path': f'input/recent{n}.c', 'sha256': digest(text.encode()),
                                    'offset': 0, 'content': text})
    return context, inquiry, ledger, ids + [log_id]


def state(inquiry, ledger):
    return {'hypotheses': list(ledger.items.values()), 'evidence': deepcopy(inquiry.evidence),
            'issues': deepcopy(inquiry.issues), 'focus': inquiry.focus,
            'probe_history': deepcopy(inquiry.probe_history)}


class DecisionSelectionTests(unittest.TestCase):
    def project(self, context, inquiry, ledger, limit=4500, **kwargs):
        history, visible, stats = context.project(limit, 0, decision_evidence_selection=True,
                                                  decision_state=state(inquiry, ledger), **kwargs)
        self.assertLessEqual(len(json_bytes(history)), limit)
        self.assertEqual(len(json_bytes(history)), stats['body_history_bytes'])
        return json.loads(history[0]['content']), visible, stats

    def test_early_support_counter_and_log_survive_recent_source_pressure(self):
        c, q, h, ids = fixture()
        old, _, _ = c.project(4500, 0)
        self.assertNotIn('input/early.c', [r['path'] for r in json.loads(old[0]['content'])['source_evidence']])
        data, visible, stats = self.project(c, q, h)
        self.assertTrue({'input/early.c', 'input/counter.c'} <= {r['path'] for r in visible})
        self.assertIn(99, [r['line'] for r in data['log_evidence']])
        audit = stats['decision_selection']
        self.assertTrue(all(r['visibility'] == 'visible' for r in audit['references']))

    def test_shared_evidence_is_not_inserted_twice_and_status_does_not_suppress_counter(self):
        c, q, h, ids = fixture()
        h.record(claim='A conflicting alternative', status='contradicted', explanation='Still uncertain.',
                 support_ids=[ids[1]], counter_ids=[ids[0]])
        data, visible, stats = self.project(c, q, h)
        keys = [(r['path'], r['offset'], r['end_offset']) for r in data['source_evidence']]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(sum(r['path'] == 'input/early.c' for r in visible), 1)
        self.assertEqual(len(stats['decision_selection']['focus_hypotheses']), 2)

    def test_no_hypothesis_and_disabled_are_exact_legacy_history(self):
        c, q, h, _ = fixture()
        old, visible, _ = c.project(4500, 0)
        disabled, v2, _ = c.project(4500, 0, decision_evidence_selection=False, decision_state=state(q, h))
        self.assertEqual((old, visible), (disabled, v2))
        h.items.clear()
        data, v3, stats = self.project(c, q, h)
        self.assertEqual(json.loads(old[0]['content']), data)
        self.assertEqual(visible, v3)
        self.assertEqual(stats['decision_selection']['fallback_reason'], 'no_hypotheses')

    def test_stale_reference_missing_raw_and_truncated_log_never_become_visible(self):
        c, q, h, ids = fixture()
        c.invalidate(['input/early.c']); q.invalidate(['input/early.c'])
        q.evidence[ids[1]]['visible'] = False
        c.sources.pop(('input/counter.c', q.evidence[ids[1]]['sha256']))
        c.logs[99]['truncated'] = True
        data, visible, stats = self.project(c, q, h)
        self.assertFalse({'input/early.c', 'input/counter.c'} & {r['path'] for r in visible})
        self.assertTrue(all(r['visibility'] != 'visible' for r in stats['decision_selection']['references']))

    def test_tiny_budget_escaped_multibyte_and_large_reference_keep_exact_limit(self):
        c, q, h, ids = fixture()
        ref = q.evidence[ids[0]]
        text = '中文\\"\\n' * 3000
        c.sources[(ref['path'], ref['sha256'])] = [(0, text)]
        # This synthetic larger observation is explicitly present, not fetched.
        ref['end_offset'] = len(text)
        for limit in (1200, 2048, 3000, 6500, 10000):
            data, visible, stats = self.project(c, q, h, limit)
            self.assertTrue(visible or data['log_evidence'])
            if 'decision_evidence' in data:
                self.assertIn('omitted', json.dumps(data['decision_evidence']))

    def test_export_restore_keeps_selection_deterministic(self):
        c, q, h, _ = fixture()
        clone = EvidenceContext.restore(c.export())
        a = self.project(c, q, h)
        b = self.project(clone, q, h)
        self.assertEqual(a, b)
