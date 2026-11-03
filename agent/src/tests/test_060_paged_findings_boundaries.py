"""Observed analysis pages remain scoped, bounded and honest after projection."""
import json
import tempfile
import unittest
from pathlib import Path

from src.common import AgentError, digest, json_bytes
from src.error_coverage import ErrorCoverage
from src.evidence_context import EvidenceContext
from src.source_navigation import page
from src.source_tools import SourceTools
from src.tests.test_error_coverage import Tools as CoverageTools


class PagedFindingBoundaries(unittest.TestCase):
    def context(self, revision='candidate-a'):
        context = EvidenceContext({})
        context.set_candidate({'candidate_sha256': revision})
        return context

    def projected(self, context):
        history, visible, _ = context.project(200000, 0)
        self.assertEqual(visible, [], 'Analysis locations must not become observed source')
        return json.loads(history[0]['content'])['recent_findings']

    def scans(self, context, tool='inspect_impact'):
        return self.projected(context).get(tool, {}).get('scans', [])

    def impact(self, count=6, warnings=None):
        return {'related_sites': [{'path': f'input/site{i}.c', 'line': i + 1}
                                  for i in range(count)],
                'warnings': warnings or [], 'source_observed': False,
                'repair_verified': False, 'scan_complete': True}

    def observe_impact(self, context, result, offset, limit):
        receipt = page(result, ['related_sites', 'warnings'], offset, limit)
        context.observe('inspect_impact', receipt, {'offset': offset, 'limit': limit})
        return receipt

    def test_same_scan_merges_overlapping_pages_without_duplicate_facts(self):
        context = self.context()
        result = self.impact(5)
        for offset, limit in [(0, 3), (2, 3), (0, 3)]:
            self.observe_impact(context, result, offset, limit)
        scans = self.scans(context)
        self.assertEqual(len(scans), 1)
        self.assertEqual(scans[0]['related_sites'], result['related_sites'])
        self.assertTrue(scans[0]['coverage']['all_pages_observed'])
        self.assertTrue(scans[0]['retained_entries_complete'])

    def test_candidate_switch_and_invalidation_discard_previous_analysis(self):
        context = self.context()
        self.observe_impact(context, self.impact(2), 0, 1)
        context.set_candidate({'candidate_sha256': 'candidate-b'})
        self.observe_impact(context, {'related_sites': [{'path': 'input/current.c'}],
                                     'warnings': []}, 0, 1)
        scans = self.scans(context)
        self.assertEqual(len(scans), 1)
        self.assertEqual(scans[0]['candidate_sha256'], 'candidate-b')
        self.assertEqual(scans[0]['related_sites'], [{'path': 'input/current.c'}])
        context.invalidate(['input/any-other-file.c'])
        self.assertEqual(self.scans(context), [])

    def test_build_paths_are_semantic_identity_but_offset_and_limit_are_not(self):
        context = self.context()
        keys = ['dependencies', 'commands', 'build_systems', 'generator_references', 'warnings']
        for scope, names in [(['input/a.toml'], ['dep-a', 'dep-b']),
                             (['input/b.toml'], ['dep-c', 'dep-d'])]:
            result = {key: [] for key in keys}
            result['dependencies'] = [{'declaration': name} for name in names]
            for offset, limit in [(0, 1), (1, 2)]:
                context.observe('inspect_build', page(result, keys, offset, limit),
                                {'paths': scope, 'offset': offset, 'limit': limit})
        scans = self.scans(context, 'inspect_build')
        self.assertEqual(len(scans), 2)
        by_path = {tuple(scan['arguments']['paths']): scan for scan in scans}
        self.assertEqual(by_path[('input/a.toml',)]['dependencies'],
                         [{'declaration': 'dep-a'}, {'declaration': 'dep-b'}])
        self.assertEqual(by_path[('input/b.toml',)]['dependencies'],
                         [{'declaration': 'dep-c'}, {'declaration': 'dep-d'}])
        self.assertTrue(all('offset' not in s['arguments'] and 'limit' not in s['arguments'] for s in scans))

    def test_relation_and_query_each_isolate_scans(self):
        context = self.context()
        for query, relation, label in [('alpha', 'all', 'a'), ('beta', 'all', 'b'),
                                       ('alpha', 'caller', 'c')]:
            result = {'sites': [{'path': 'input/' + label}], 'artifact_paths': [], 'warnings': []}
            context.observe('inspect_relations', page(result, ['sites', 'artifact_paths', 'warnings']),
                            {'query': query, 'relation': relation})
        scans = self.scans(context, 'inspect_relations')
        self.assertEqual(len(scans), 3)
        self.assertEqual({(s['arguments']['query'], s['arguments']['relation']): s['sites'] for s in scans},
                         {('alpha', 'all'): [{'path': 'input/a'}],
                          ('beta', 'all'): [{'path': 'input/b'}],
                          ('alpha', 'caller'): [{'path': 'input/c'}]})

    def test_argument_object_key_order_does_not_split_same_scan(self):
        context = self.context()
        result = {'sites': [{'path': 'input/a.c'}, {'path': 'input/b.c'}],
                  'artifact_paths': [], 'warnings': []}
        keys = ['sites', 'artifact_paths', 'warnings']
        context.observe('inspect_relations', page(result, keys, 0, 1),
                        {'query': 'alpha', 'relation': 'all', 'offset': 0, 'limit': 1})
        context.observe('inspect_relations', page(result, keys, 1, 1),
                        {'relation': 'all', 'limit': 1, 'offset': 1, 'query': 'alpha'})
        scans = self.scans(context, 'inspect_relations')
        self.assertEqual(len(scans), 1)
        self.assertEqual(scans[0]['sites'], result['sites'])
        self.assertTrue(scans[0]['coverage']['all_pages_observed'])

    def test_entry_object_key_order_does_not_duplicate_same_fact(self):
        context = self.context()
        result = {'related_sites': [{'path': 'input/a.c', 'line': 1},
                                    {'line': 1, 'path': 'input/a.c'}], 'warnings': []}
        self.observe_impact(context, result, 0, 1)
        self.observe_impact(context, result, 1, 1)
        scan = self.scans(context)[0]
        self.assertEqual(scan['related_sites'], [{'path': 'input/a.c', 'line': 1}])
        self.assertEqual(scan['coverage']['lists']['related_sites'], [[0, 2]])
        self.assertTrue(scan['coverage']['all_pages_observed'])

    def test_last_page_first_and_missing_middle_never_claim_full_observation(self):
        context = self.context()
        result = self.impact(6)
        last = self.observe_impact(context, result, 4, 2)
        self.assertTrue(last['complete'])
        self.assertFalse(self.scans(context)[0]['coverage']['all_pages_observed'])
        self.observe_impact(context, result, 0, 2)
        scan = self.scans(context)[0]
        self.assertFalse(scan['coverage']['all_pages_observed'])
        self.assertFalse(scan['retained_entries_complete'])
        self.assertEqual(scan['coverage']['ranges'], [[0, 2], [4, 6]])
        self.observe_impact(context, result, 2, 2)
        self.assertTrue(self.scans(context)[0]['coverage']['all_pages_observed'])

    def test_each_list_covers_only_its_returned_entries_including_empty_tail(self):
        context = self.context()
        result = self.impact(5, [{'kind': 'warning', 'path': 'input/one.c'}])
        self.observe_impact(context, result, 0, 2)
        self.observe_impact(context, result, 2, 2)
        self.observe_impact(context, result, 4, 2)
        scan = self.scans(context)[0]
        self.assertEqual(scan['related_sites'], result['related_sites'])
        self.assertEqual(scan['warnings'], result['warnings'])
        self.assertEqual(scan['coverage']['lists']['related_sites'], [[0, 5]])
        self.assertEqual(scan['coverage']['lists']['warnings'], [[0, 1]])
        self.assertTrue(scan['coverage']['all_pages_observed'])

    def test_observed_empty_result_is_complete_without_invented_entries(self):
        context = self.context()
        self.observe_impact(context, self.impact(0), 0, 5)
        scan = self.scans(context)[0]
        self.assertEqual(scan['related_sites'], [])
        self.assertEqual(scan['warnings'], [])
        self.assertEqual(scan['coverage']['total'], 0)
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertTrue(scan['retained_entries_complete'])

    def test_response_byte_reduction_does_not_cover_unreturned_requested_items(self):
        context = self.context()
        result = self.impact(8)
        for item in result['related_sites']:
            item['text'] = 'x' * 6000
        receipt = self.observe_impact(context, result, 0, 8)
        self.assertLess(receipt['next_offset'], 8, 'Fixture must trigger real page byte reduction')
        returned = len(receipt['related_sites'])
        scan = self.scans(context)[0]
        self.assertEqual(len(scan['related_sites'])+scan['display']['omitted_entries'], returned)
        self.assertEqual(scan['coverage']['ranges'], [[0, returned]])
        self.assertFalse(scan['coverage']['all_pages_observed'])

    def test_entry_truncation_survives_full_page_coverage_as_content_loss(self):
        context = self.context()
        result = self.impact(1)
        result['related_sites'][0]['text'] = 'x' * 9000
        receipt = self.observe_impact(context, result, 0, 1)
        self.assertTrue(receipt['analysis_truncated'])
        scan = self.scans(context)[0]
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertTrue(scan['related_sites'][0]['entry_truncated'])
        self.assertFalse(scan['retained_entries_complete'])
        self.assertIn('analysis_truncated', json.dumps(scan['page_metadata']))

    def test_static_scan_incompleteness_is_not_promoted_to_verification(self):
        context = self.context()
        result = self.impact(2)
        result.update(scan_complete=False, unreadable_files=1,
                      warnings=[{'kind': 'unreadable_source', 'path': 'input/private.c'}])
        self.observe_impact(context, result, 0, 1)
        self.observe_impact(context, result, 1, 1)
        scan = self.scans(context)[0]
        metadata = json.dumps(scan['page_metadata'])
        self.assertIn('"scan_complete": false', metadata)
        self.assertIn('"repair_verified": false', metadata)
        self.assertEqual(scan['warnings'], result['warnings'])

    def coverage(self, text):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / 'build.log'
        path.write_text(text, encoding='utf-8')
        return ErrorCoverage(path)

    def test_error_coverage_full_auxiliary_list_and_pagination_truncated_flag(self):
        context = self.context()
        coverage = self.coverage('#MISSING: 2# one@Base 1\n#MISSING: 2# two@Base 1\n')
        for offset in [0, 1]:
            receipt = coverage.audit(CoverageTools(), offset=offset, limit=1)
            self.assertEqual(receipt['truncated'], offset == 0)
            context.observe('inspect_errors', receipt, {'offset': offset, 'limit': 1})
        scan = self.scans(context, 'inspect_errors')[0]
        self.assertEqual([item['id'] for item in scan['items']], ['E1', 'E2'])
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertTrue(scan['retained_entries_complete'])
        metadata = json.dumps(scan['page_metadata'])
        self.assertIn('unchanged_required', metadata)
        self.assertIn('E2', metadata)
        self.assertIn('"repair_verified": false', metadata)

    def test_error_coverage_initial_evidence_truncation_remains_visible(self):
        context = self.context()
        coverage = self.coverage('#MISSING: 2# two@Base 1 [line truncated]\n')
        receipt = coverage.audit(CoverageTools(), offset=0, limit=1)
        self.assertTrue(receipt['evidence_truncated'])
        context.observe('inspect_errors', receipt, {'offset': 0, 'limit': 1})
        scan = self.scans(context, 'inspect_errors')[0]
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertIn('"evidence_truncated": true', json.dumps(scan['page_metadata']))
        self.assertFalse(scan['retained_entries_complete'])

    def test_repeat_page_with_cache_and_inquiry_updates_does_not_grow_retention(self):
        context = self.context()
        receipt = page(self.impact(2), ['related_sites', 'warnings'], 0, 1)
        context.observe('inspect_impact', receipt, {'offset': 0, 'limit': 1})
        before = self.projected(context)['analysis_retention']['retained_pages']
        for index in range(40):
            variant = {**receipt, 'analysis_cache': {'hit': bool(index % 2), 'candidate_sha256': 'candidate-a'},
                       'inquiry_probe': {'evidence_ids': [str(index)]}}
            context.observe('inspect_impact', variant, {'offset': 0, 'limit': 1})
        findings = self.projected(context)
        self.assertEqual(findings['analysis_retention']['retained_pages'], before)
        self.assertEqual(findings['inspect_impact']['scans'][0]['related_sites'], receipt['related_sites'])

    def test_cached_receipt_for_another_candidate_is_rejected_with_visible_omission(self):
        context = self.context('candidate-current')
        receipt = page(self.impact(1), ['related_sites', 'warnings'], 0, 1)
        receipt['analysis_cache'] = {'candidate_sha256': 'candidate-stale', 'hit': True}
        context.observe('inspect_impact', receipt, {'offset': 0, 'limit': 1})
        findings = self.projected(context)
        self.assertEqual(findings.get('inspect_impact', {}).get('scans', []), [])
        self.assertEqual(findings['analysis_retention']['retained_pages'], 0)
        self.assertEqual(findings['analysis_retention']['omitted_pages'], 1)
        self.assertNotIn('input/site0.c', json.dumps(findings))

    def test_unknown_call_identity_never_merges_build_or_relations_pages(self):
        cases = [
            ('inspect_build', ['dependencies', 'commands', 'build_systems', 'generator_references', 'warnings'],
             {'dependencies': [{'declaration': 'dep-a'}, {'declaration': 'dep-b'}]}),
            ('inspect_relations', ['sites', 'artifact_paths', 'warnings'],
             {'sites': [{'path': 'input/a.c'}, {'path': 'input/b.c'}]}),
        ]
        for tool, keys, result in cases:
            with self.subTest(tool=tool):
                context = self.context()
                for offset in [0, 1]:
                    context.observe(tool, page(result, keys, offset, 1))
                scans = self.scans(context, tool)
                self.assertEqual(len(scans), 2)
                for scan in scans:
                    self.assertFalse(scan['identity_known'])
                    self.assertFalse(scan['coverage']['all_pages_observed'])
                    self.assertFalse(scan['retained_entries_complete'])
                    self.assertEqual(len(scan[keys[0]]), 1)

    def test_json_checkpoint_roundtrip_preserves_holes_then_accepts_missing_page(self):
        context = self.context()
        result = self.impact(6)
        for offset in [0, 4]:
            self.observe_impact(context, result, offset, 2)
        state = json.loads(json.dumps(context.export()))
        self.assertEqual(state['schema_version'], 2)
        resumed = EvidenceContext.restore(state)
        self.assertEqual(self.scans(resumed), self.scans(context))
        self.observe_impact(resumed, result, 2, 2)
        scan = self.scans(resumed)[0]
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertEqual(scan['related_sites'], result['related_sites'])

    def test_old_checkpoint_format_is_explicitly_rejected(self):
        state = self.context().export()
        state.pop('schema_version', None)
        with self.assertRaises(ValueError):
            EvidenceContext.restore(state)

    def test_analysis_locations_do_not_authorize_source_edits_after_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'repo/input').mkdir(parents=True)
            content = b'int value = 1;\n'
            (root / 'repo/input/value.c').write_bytes(content)
            tools = SourceTools(root / 'repo', root / 'state')
            context = self.context(tools.candidate()['candidate_sha256'])
            result = self.impact(0)
            result['related_sites'] = [{'path': 'input/value.c', 'sha256': digest(content),
                                        'offset': 0, 'text': content.decode()}]
            self.observe_impact(context, result, 0, 1)
            _, visible, _ = context.project(16000, 0)
            context.restrict_observations(tools, visible)
            self.assertEqual(tools._observed, {})
            with self.assertRaises(AgentError):
                tools.apply_edits([{'kind': 'edit', 'path': 'input/value.c',
                                    'expected_sha256': digest(content), 'old_text': 'value = 1',
                                    'new_text': 'value = 2', 'reason': 'Synthetic attempted edit'}])
            self.assertEqual((root / 'repo/input/value.c').read_bytes(), content)

    def test_page_and_scan_caps_make_omission_visible_in_projection_and_checkpoint(self):
        from src.paged_findings import PagedFindings
        context = self.context()
        result = self.impact(PagedFindings.MAX_PAGES + 5)
        for offset in range(PagedFindings.MAX_PAGES + 5):
            self.observe_impact(context, result, offset, 1)
        findings = self.projected(context)
        self.assertGreater(findings['analysis_retention']['omitted_pages'], 0)
        self.assertLessEqual(findings['analysis_retention']['retained_pages'], PagedFindings.MAX_PAGES)
        self.assertFalse(findings['inspect_impact']['scans'][0]['retained_entries_complete'])
        for index in range(PagedFindings.MAX_SCANS + 3):
            context.observe('inspect_relations', page({'sites': [{'path': f'input/q{index}.c'}]}, ['sites']),
                            {'query': str(index), 'relation': 'all'})
        findings = self.projected(context)
        all_scans = sum(len(value.get('scans', [])) for value in findings.values() if isinstance(value, dict))
        self.assertLessEqual(all_scans, PagedFindings.MAX_SCANS)
        self.assertGreater(findings['analysis_retention']['omitted_pages'], 0)

    def test_entry_capacity_discards_whole_pages_with_visible_missing_coverage(self):
        from src.paged_findings import PagedFindings
        context = self.context()
        result = self.impact(600)
        for offset in [0, 200, 400]:
            self.observe_impact(context, result, offset, 200)
        findings = self.projected(context)
        retention = findings['analysis_retention']
        self.assertLessEqual(retention['retained_entries'], PagedFindings.MAX_ENTRIES)
        self.assertGreater(retention['omitted_pages'], 0)
        scan = findings['inspect_impact']['scans'][0]
        self.assertFalse(scan['coverage']['all_pages_observed'])
        self.assertFalse(scan['retained_entries_complete'])
        self.assertEqual(len(scan['related_sites'])+scan['display']['omitted_entries'], retention['retained_entries'])

    def test_byte_capacity_is_enforced_even_below_page_and_entry_limits(self):
        from src.paged_findings import PagedFindings
        context = self.context()
        result = self.impact(15)
        for item in result['related_sites']:
            item['text'] = 'x' * 5000
        for offset in [0, 5, 10]:
            self.observe_impact(context, result, offset, 5)
        findings = self.projected(context)
        retention = findings['analysis_retention']
        self.assertLess(retention['retained_pages'], PagedFindings.MAX_PAGES)
        self.assertLess(retention['retained_entries'], PagedFindings.MAX_ENTRIES)
        self.assertLessEqual(retention['bytes'], PagedFindings.MAX_BYTES)
        self.assertLessEqual(len(json_bytes(context.export()['findings'])), PagedFindings.MAX_BYTES)
        self.assertGreater(retention['omitted_pages'], 0)
        scan = findings['inspect_impact']['scans'][0]
        self.assertFalse(scan['retained_entries_complete'])
        self.assertNotIn(result['related_sites'][0], scan['related_sites'])

    def test_tight_context_marks_omitted_analysis_and_larger_projection_recovers_it(self):
        context = self.context()
        result = self.impact(2)
        for item in result['related_sites']:
            item['text'] = 'x' * 4000
        self.observe_impact(context, result, 0, 1)
        self.observe_impact(context, result, 1, 1)
        history, visible, stats = context.project(3000, 0)
        compact = json.loads(history[0]['content'])
        self.assertEqual(visible, [])
        self.assertLessEqual(stats['body_history_bytes'], 3000)
        self.assertNotIn('inspect_impact', compact['recent_findings'])
        self.assertIn('inspect_impact', compact['omitted_findings'])
        scan = self.scans(context)[0]
        self.assertEqual(context.findings.projected()['inspect_impact']['scans'][0]['related_sites'], result['related_sites'])
        self.assertTrue(scan['retained_entries_complete'])
        self.assertEqual(len(scan['related_sites'])+scan['display']['omitted_entries'], 2)

    def test_disagreeing_page_totals_do_not_claim_complete_scan(self):
        context = self.context()
        self.observe_impact(context, self.impact(3), 0, 2)
        self.observe_impact(context, self.impact(4), 2, 2)
        scan = self.scans(context)[0]
        self.assertIsNone(scan['coverage']['total'])
        self.assertFalse(scan['coverage']['all_pages_observed'])
        self.assertFalse(scan['retained_entries_complete'])


if __name__ == '__main__':
    unittest.main()
