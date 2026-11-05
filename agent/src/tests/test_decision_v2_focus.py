"""Pure, pre-labelled relevance fixtures for decision-evidence.2."""
from copy import deepcopy
import unittest

from src.common import digest
from src.decision_evidence_selection import DecisionSelection, source_key


class DecisionV2FocusTests(unittest.TestCase):
    def fixture(self, count=3):
        evidence, sources, hypotheses = {}, [], []
        for number in range(count):
            identity, path = 'E' + str(number), 'input/file' + str(number) + '.c'
            text = 'independent observed source ' + str(number)
            raw = {'path': path, 'sha256': digest(text.encode()), 'offset': 0,
                   'end_offset': len(text), 'content': text}
            sources.append(raw)
            evidence[identity] = {'id': identity, 'kind': 'source', 'path': path,
                'sha256': raw['sha256'], 'offset': 0, 'end_offset': len(text),
                'visible': True, 'stale': False, 'issue_ids': []}
            hypotheses.append({'id': 'H' + str(number), 'support_ids': [identity],
                'counter_ids': [], 'status': 'investigating', 'gaps': []})
        return {'hypotheses': hypotheses, 'evidence': evidence, 'issues': {},
                'focus': None, 'probe_history': [], 'modified_paths': []}, sources

    def select(self, state, sources):
        return DecisionSelection(state, sources, {}, 'a' * 64)

    def test_all_read_paths_and_old_accumulation_are_not_a_current_focus(self):
        state, sources = self.fixture(12)
        # This legacy pool is every file ever read, including old hypotheses.
        state['paths'] = [ref['path'] for ref in sources]
        result = self.select(state, sources)
        self.assertEqual(result.fallback, 'no_active_association')
        self.assertEqual(result.focus, [])
        self.assertEqual(result.order, [])
        self.assertEqual(len(result.audit(4000, 1000)['references']), 12)

    def test_current_explicit_issue_excludes_old_and_latest_unrelated_hypotheses(self):
        state, sources = self.fixture()
        state.update(focus='Q-current', issues={'Q-current': {'evidence_ids': ['E1']}},
                     paths=[ref['path'] for ref in sources])
        result = self.select(state, sources)
        self.assertEqual([row['id'] for row in result.focus], ['H1'])
        self.assertEqual(result.focus[0]['association'], 'explicit_issue')
        self.assertEqual(result.order, [source_key(sources[1])])
        self.assertEqual({row['id'] for row in result.references}, {'E0', 'E1', 'E2'})

    def test_probe_provenance_distinguishes_explicit_from_inherited_focus(self):
        state, sources = self.fixture(2)
        for ref in state['evidence'].values():
            ref['issue_ids'] = ['Q']
        state.update(focus='Q', issues={'Q': {'evidence_ids': []}}, probe_history=[
            {'issue_id': 'Q', 'association': 'inherited_focus', 'evidence_ids': ['E0']},
            {'issue_id': 'Q', 'association': 'explicit', 'evidence_ids': ['E1']}])
        result = self.select(state, sources)
        self.assertEqual([row['id'] for row in result.focus], ['H1'])
        self.assertEqual(result.focus[0]['association'], 'explicit_issue')
        state['probe_history'].pop()
        result = self.select(state, sources)
        self.assertEqual([row['id'] for row in result.focus], ['H0'])
        self.assertEqual(result.focus[0]['association'], 'inherited_focus')

    def test_legacy_issue_membership_does_not_claim_an_explicit_origin(self):
        state, sources = self.fixture(1)
        state.pop('probe_history')
        state.update(focus='Q', issues={'Q': {'evidence_ids': []}})
        state['evidence']['E0']['issue_ids'] = ['Q']
        result = self.select(state, sources)
        self.assertEqual(result.focus[0]['association'], 'controller_rule')
        self.assertEqual(result.focus[0]['association_source'], 'evidence_issue_membership_unknown_origin')
        self.assertFalse(result.audit(4000, 1000)['association_is_proof'])

    def test_only_actual_modified_paths_make_path_overlap_relevant(self):
        state, sources = self.fixture()
        state['paths'] = [ref['path'] for ref in sources]
        state['modified_paths'] = [sources[2]['path']]
        result = self.select(state, sources)
        self.assertEqual([row['id'] for row in result.focus], ['H2'])
        self.assertEqual(result.focus[0]['association'], 'modified_path_overlap')
        self.assertEqual(result.order, [source_key(sources[2])])
        state['modified_paths'] = []
        self.assertEqual(self.select(state, sources).fallback, 'no_active_association')

    def test_switching_issue_changes_roster_without_mutating_history(self):
        state, sources = self.fixture(2)
        state['issues'] = {'Q-old': {'evidence_ids': ['E0']}, 'Q-now': {'evidence_ids': ['E1']}}
        state['focus'] = 'Q-old'
        original = deepcopy(state)
        self.assertEqual(self.select(state, sources).order, [source_key(sources[0])])
        self.assertEqual(state, original)
        state['focus'] = 'Q-now'
        result = self.select(state, sources)
        self.assertEqual(result.order, [source_key(sources[1])])
        self.assertEqual([row['id'] for row in result.focus], ['H1'])

    def test_roster_is_bounded_at_best_tier_and_excluded_refs_remain_auditable(self):
        state, sources = self.fixture(10)
        state.update(focus='Q', issues={'Q': {'evidence_ids': list(state['evidence'])}})
        result = self.select(state, sources)
        self.assertEqual([row['id'] for row in result.focus], ['H0', 'H1', 'H2', 'H3'])
        self.assertEqual(result.order, [source_key(ref) for ref in sources[:4]])
        audit = result.audit(4000, 1000)
        self.assertEqual(audit['omitted_hypotheses'], 6)
        self.assertEqual(audit['hypotheses_total'], 10)
        self.assertEqual(len(audit['references']), 10)
        self.assertEqual({row['id'] for row in audit['omitted_hypothesis_details']},
                         {'H4', 'H5', 'H6', 'H7', 'H8', 'H9'})

    def test_status_revision_and_latest_position_do_not_rank_confidence(self):
        state, sources = self.fixture(3)
        state.update(focus='Q', issues={'Q': {'evidence_ids': ['E0', 'E1', 'E2']}})
        expected = [source_key(ref) for ref in sources]
        for statuses in [('contradicted', 'unresolved', 'supported'),
                         ('supported', 'investigating', 'contradicted')]:
            with self.subTest(statuses=statuses):
                for index, row in enumerate(state['hypotheses']):
                    row.update(status=statuses[index], revision=1000 if index == 2 else 1)
                result = self.select(state, sources)
                self.assertEqual(result.order, expected)
                self.assertEqual([row['id'] for row in result.focus], ['H0', 'H1', 'H2'])

    def test_wrong_focused_hypothesis_keeps_counter_turns_and_shared_ref_deduplication(self):
        state, sources = self.fixture(3)
        state['hypotheses'] = [
            {'id': 'H-wrong', 'support_ids': ['E0'], 'counter_ids': ['E1'], 'status': 'supported'},
            {'id': 'H-alternative', 'support_ids': ['E1'], 'counter_ids': ['E0'], 'status': 'contradicted'}]
        state.update(focus='Q', issues={'Q': {'evidence_ids': ['E0', 'E1']}})
        first, second = deepcopy(sources[0]), deepcopy(sources[0])
        first.update(end_offset=10, content=first['content'][:10])
        second.update(offset=10, content=second['content'][10:])
        result = self.select(state, [first, second, *sources[1:]])
        self.assertEqual(result.order[:2], [source_key(first), source_key(sources[1])])
        self.assertEqual(len(result.order), len(set(result.order)))
        shared = next(row for row in result.references if row['id'] == 'E1')
        self.assertEqual({link['role'] for link in shared['links']}, {'support', 'counter'})

    def test_missing_raw_is_retained_in_audit_and_fallback_is_explicit(self):
        state, sources = self.fixture(1)
        state.update(focus='Q', issues={'Q': {'evidence_ids': ['E0', 'missing']}})
        state['hypotheses'][0]['counter_ids'] = ['missing']
        result = self.select(state, [])
        self.assertEqual(result.fallback, 'no_available_raw_references')
        self.assertEqual({row['id'] for row in result.references}, {'E0', 'missing'})
        state['hypotheses'] = []
        self.assertEqual(self.select(state, sources).fallback, 'no_hypotheses')
