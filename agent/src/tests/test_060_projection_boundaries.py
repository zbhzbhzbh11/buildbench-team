"""Wire-budget projections show complete facts without changing retained evidence."""
import json
import tempfile
import unittest
from pathlib import Path

from src.common import AgentError, digest, json_bytes
from src.evidence_context import EvidenceContext
from src.paged_findings import PAGE_KEYS
from src.source_navigation import page
from src.source_tools import SourceTools


class ProjectionBoundaries(unittest.TestCase):
    def context(self, modified=True):
        context = EvidenceContext({})
        candidate = {'candidate_sha256': 'a' * 64, 'verification_status': 'unverified',
                     'modified_paths': [], 'changes': [], 'diff': ''}
        if modified:
            candidate.update(modified_paths=['input/edit.c'], changes=[{
                'path': 'input/edit.c', 'kind': 'modify',
                'before': {'sha256': 'b' * 64, 'mode': 420},
                'after': {'sha256': 'c' * 64, 'mode': 420}}],
                diff='--- a/input/edit.c\n+++ b/input/edit.c\n@@ -1 +1 @@\n-old\n+new\n')
        context.set_candidate(candidate)
        return context

    def project(self, context, limit=20000, recent_groups=0):
        history, visible, stats = context.project(limit, recent_groups)
        self.assertLessEqual(len(json_bytes(history)), limit)
        self.assertEqual(stats['body_history_bytes'], len(json_bytes(history)))
        data = json.loads(history[0]['content'])
        if 'analysis_display' in data:
            shown = [scan for value in data['recent_findings'].values()
                     if isinstance(value, dict) for scan in value.get('scans', [])]
            summary = data['analysis_display']
            self.assertEqual(summary['shown_scans'], len(shown))
            self.assertEqual(summary['omitted_scans'], summary['retained_scans'] - len(shown))
            self.assertEqual(summary['complete'], summary['omitted_scans'] == 0
                             and all(scan['display']['complete'] for scan in shown))
        return data, visible, history

    def observe(self, context, tool, result, offset=0, limit=20, **arguments):
        receipt = page(result, PAGE_KEYS[tool], offset, limit)
        context.observe(tool, receipt, {'offset': offset, 'limit': limit, **arguments})
        return receipt

    def source_pressure(self, context, count=5, size=12000):
        for index in range(count):
            text = str(index) + 'x' * size
            context.observe('read_file', {'path': f'input/read{index}.c',
                'sha256': digest(text.encode()), 'offset': 0, 'content': text})

    def scan(self, data, tool='inspect_impact'):
        return data['recent_findings'][tool]['scans'][0]

    def assert_display_counts(self, scan):
        display = scan['display']
        self.assertEqual(display['shown_entries'], sum(v['shown'] for v in display['lists'].values()))
        self.assertEqual(display['omitted_entries'], sum(v['omitted'] for v in display['lists'].values()))
        self.assertEqual(display['complete'], display['omitted_entries'] == 0)
        for key, counts in display['lists'].items():
            self.assertEqual(counts['shown'], len(scan[key]))

    def test_categories_receive_complete_entries_despite_source_pressure(self):
        context = self.context()
        build = {key: [] for key in PAGE_KEYS['inspect_build']}
        for key in ('dependencies', 'commands', 'build_systems', 'generator_references'):
            build[key] = [{'path': f'input/{key}{i}.c', 'label': key, 'text': 'fact ' * 80}
                          for i in range(12)]
        self.observe(context, 'inspect_build', build)
        impact = {'related_sites': [{'path': f'input/impact{i}.c', 'text': 'site ' * 80}
                                   for i in range(12)], 'warnings': []}
        self.observe(context, 'inspect_impact', impact)
        relations = {'sites': [{'path': f'input/relation{i}.c', 'text': 'relation ' * 50}
                               for i in range(12)], 'artifact_paths': ['input/artifact.c'],
                     'warnings': []}
        self.observe(context, 'inspect_relations', relations, query='artifact.c')
        self.source_pressure(context)
        data, visible, _ = self.project(context, 26000)
        for tool, original in [('inspect_build', build), ('inspect_impact', impact),
                               ('inspect_relations', relations)]:
            scan = self.scan(data, tool)
            self.assert_display_counts(scan)
            for key in PAGE_KEYS[tool]:
                if original[key]:
                    self.assertTrue(scan[key], f'{tool}.{key} must get a display opportunity')
                    self.assertTrue(all(entry in original[key] for entry in scan[key]))
        self.assertTrue(visible, 'Analysis and candidate reservations must leave source space')
        self.assertIsNotNone(data['candidate_overview'])
        self.assertEqual(data['analysis_display']['retained_scans'], 3)
        self.assertEqual(data['analysis_display']['shown_scans'], 3)

    def test_oversized_first_entry_does_not_hide_later_small_entries(self):
        context = self.context(False)
        result = {'related_sites': [
            {'path': 'input/huge.c', 'text': 'x' * 7000},
            {'path': 'input/small.c', 'text': 'complete small fact'}], 'warnings': []}
        self.observe(context, 'inspect_impact', result)
        self.source_pressure(context)
        data, _, _ = self.project(context, 10000)
        scan = self.scan(data)
        self.assertEqual(scan['related_sites'], [result['related_sites'][1]])
        self.assertFalse(scan['display']['complete'])
        self.assertEqual(scan['display']['lists']['related_sites'],
                         {'shown': 1, 'omitted': 1, 'ranges': [[1, 2]]})
        self.assert_display_counts(scan)

    def test_oversized_prefix_does_not_spend_category_turns_before_a_small_fact(self):
        context = self.context(False)
        result = {key: [] for key in PAGE_KEYS['inspect_build']}
        small = {'path': 'input/small-dependency.c', 'text': 'd' * 350}
        result['dependencies'] = [{'path': f'input/large{i}.c', 'text': 'x' * 4000}
                                  for i in range(5)] + [small]
        result['commands'] = [{'path': f'input/command{i}.c', 'text': 'c' * 350}
                              for i in range(10)]
        self.observe(context, 'inspect_build', result)
        data, _, _ = self.project(context, 10000)
        scan = self.scan(data, 'inspect_build')
        self.assertEqual(scan['dependencies'], [small],
                         'Oversized facts must not let another category consume every display turn')
        self.assertTrue(scan['commands'])
        self.assertEqual(scan['display']['lists']['dependencies']['ranges'], [[5, 6]])
        self.assert_display_counts(scan)

    def test_display_ranges_keep_original_indices_and_do_not_replace_observation_coverage(self):
        context = self.context(False)
        entries = [{'path': f'input/site{i}.c', 'text': '中文完整条目' * 45} for i in range(60)]
        result = {'related_sites': entries, 'warnings': [], 'scan_complete': True,
                  'source_observed': False, 'repair_verified': False}
        for offset in (0, 20, 40):
            self.observe(context, 'inspect_impact', result, offset, 20)
        data, visible, _ = self.project(context, 14000)
        scan = self.scan(data)
        self.assertEqual(scan['coverage_scope'], 'internally_retained_observations')
        self.assertEqual(scan['coverage']['ranges'], [[0, 60]])
        self.assertTrue(scan['coverage']['all_pages_observed'])
        self.assertTrue(scan['retained_entries_complete'])
        self.assertFalse(scan['display']['complete'])
        self.assertGreater(scan['display']['shown_entries'], 0)
        shown_indices = {entries.index(entry) for entry in scan['related_sites']}
        displayed_indices = {index for start, end in scan['display']['lists']['related_sites']['ranges']
                             for index in range(start, end)}
        self.assertEqual(displayed_indices, shown_indices)
        self.assertEqual(scan['display']['omitted_entries'], 60 - len(shown_indices))
        self.assertEqual(visible, [])
        self.assert_display_counts(scan)

    def test_nonzero_page_origin_is_preserved_in_display_ranges(self):
        context = self.context(False)
        result = {'related_sites': [{'path': f'input/site{i}.c'} for i in range(9)], 'warnings': []}
        self.observe(context, 'inspect_impact', result, 5, 3)
        data, _, _ = self.project(context, 16000)
        scan = self.scan(data)
        self.assertEqual(scan['related_sites'], result['related_sites'][5:8])
        self.assertEqual(scan['display']['lists']['related_sites']['ranges'], [[5, 8]])
        self.assertEqual(scan['coverage']['ranges'], [[5, 8]])
        self.assertFalse(scan['coverage']['all_pages_observed'])
        self.assertTrue(scan['display']['complete'])

    def test_warning_content_and_static_flags_survive_partial_display(self):
        context = self.context(False)
        warnings = [{'kind': 'unreadable_source', 'path': 'input/完整警告.c',
                     'reason': 'No source observation or repair verification is granted.'}]
        entries = [{'path': f'input/site{i}.c', 'text': 'fact ' * 100} for i in range(40)]
        result = {'related_sites': entries, 'warnings': warnings, 'scan_complete': False,
                  'unreadable_files': 1, 'source_observed': False, 'repair_verified': False,
                  'scope': 'recognized source only; no build was run'}
        for offset in (0, 20):
            self.observe(context, 'inspect_impact', result, offset, 20)
        data, _, _ = self.project(context, 14000)
        scan = self.scan(data)
        self.assertEqual(scan['warnings'], warnings)
        self.assertFalse(scan['display']['complete'])
        metadata = json.dumps(scan['page_metadata'], ensure_ascii=False)
        for exact in ('"scan_complete": false', '"unreadable_files": 1',
                      '"source_observed": false', '"repair_verified": false', result['scope']):
            self.assertIn(exact, metadata)
        self.assertEqual(scan['display']['lists']['warnings']['omitted'], 0)

    def test_page_metadata_grouping_can_reconstruct_every_original_observation(self):
        context = self.context(False)
        result = {'related_sites': [{'path': f'input/site{i}.c'} for i in range(6)],
                  'warnings': [{'kind': 'unreadable_source', 'path': 'input/private.c'}],
                  'scan_complete': False, 'source_observed': False, 'repair_verified': False,
                  'unreadable_files': 1, 'scope': 'static recognized source only'}
        originals = []
        for offset in (0, 2, 4):
            receipt = self.observe(context, 'inspect_impact', result, offset, 2)
            originals.append({key: value for key, value in receipt.items()
                              if key not in PAGE_KEYS['inspect_impact']})
        data, _, _ = self.project(context, 24000)
        scan = self.scan(data)
        reconstructed = []
        for group in scan['page_metadata']:
            if 'page_observations' not in group:
                reconstructed.append(group)
                continue
            common = {key: value for key, value in group.items() if key != 'page_observations'}
            reconstructed.extend({**common, **navigation} for navigation in group['page_observations'])
        canonical = lambda value: json.dumps(value, ensure_ascii=False, sort_keys=True)
        self.assertEqual(sorted(map(canonical, reconstructed)), sorted(map(canonical, originals)))
        self.assertEqual(scan['warnings'], result['warnings'])
        self.assertTrue(scan['display']['complete'])

    def test_scan_with_unaffordable_required_warning_is_omitted_whole(self):
        context = self.context(False)
        warnings = [{'kind': 'unreadable_source', 'path': 'input/unreadable.c', 'reason': '警告' * 1100}]
        self.observe(context, 'inspect_impact', {'related_sites': [{'path': 'input/small.c'}],
                                              'warnings': warnings, 'scan_complete': False})
        data, _, _ = self.project(context, 6000)
        self.assertNotIn('inspect_impact', data['recent_findings'])
        self.assertEqual(data['analysis_display']['retained_scans'], 1)
        self.assertEqual(data['analysis_display']['shown_scans'], 0)
        self.assertEqual(data['analysis_display']['omitted_scans'], 1)
        self.assertFalse(data['analysis_display']['complete'])
        self.assertNotIn('警告', json.dumps(data, ensure_ascii=False))

    def test_empty_reservations_are_returned_to_source_evidence(self):
        context = self.context(False)
        self.source_pressure(context, count=1, size=30000)
        data, visible, _ = self.project(context, 15000)
        self.assertIsNone(data['candidate_overview'])
        self.assertEqual(data['analysis_display'], {'retained_scans': 0, 'shown_scans': 0,
                                                   'omitted_scans': 0, 'complete': True})
        self.assertGreater(sum(len(ref['content']) for ref in data['source_evidence']), 7500)
        self.assertTrue(visible)

    def test_reserved_slots_bound_actual_analysis_and_candidate_wire_contributions(self):
        from src.candidate_projection import overview_bytes
        context = self.context()
        result = {'related_sites': [{'path': f'input/site{i}.c', 'text': 'fact ' * 70}
                                   for i in range(40)], 'warnings': []}
        for offset in (0, 20):
            self.observe(context, 'inspect_impact', result, offset, 20)
        for limit in (10000, 100000):
            with self.subTest(limit=limit):
                history, _, stats = context.project(limit, 0)
                self.assertLessEqual(len(json_bytes(history)), limit)
                data = json.loads(history[0]['content'])
                base = json.loads(history[0]['content'])
                base['recent_findings'] = {'analysis_retention': data['recent_findings']['analysis_retention']}
                base['analysis_display'] = {'retained_scans': 1, 'shown_scans': 0,
                                            'omitted_scans': 1, 'complete': False}
                base['omitted_findings'] = ['inspect_impact']
                base['candidate_overview'] = None
                base['candidate_overview_omitted'] = True
                base['candidate_state'].update(modified_paths=[], modified_paths_total=1,
                                               modified_paths_omitted=1)
                wire = lambda value: len(json_bytes([{'role': 'user',
                    'content': json.dumps(value, ensure_ascii=False)}]))
                available = limit - wire(base)
                self.assertEqual(stats['analysis_slot_bytes'], min(8192, available * 3 // 10))
                self.assertEqual(stats['candidate_slot_bytes'], min(4096, available // 5))
                analysis = {key: value for key, value in data['recent_findings'].items()
                            if key != 'analysis_retention'}
                self.assertLessEqual(overview_bytes(analysis), stats['analysis_slot_bytes'])
                without_candidate = json.loads(history[0]['content'])
                without_candidate['candidate_overview'] = None
                without_candidate['candidate_overview_omitted'] = True
                without_candidate['candidate_state'].update(modified_paths=[], modified_paths_total=1,
                                                            modified_paths_omitted=1)
                self.assertLessEqual(wire(data) - wire(without_candidate), stats['candidate_slot_bytes'])

    def test_long_multibyte_paths_are_omitted_whole_under_small_wire_budgets(self):
        context = self.context(False)
        paths = ['input/' + '长路径' * 1500 + '.c', 'input/short.c']
        context.set_candidate({'candidate_sha256': 'd' * 64, 'modified_paths': paths,
                               'changes': [], 'diff': '', 'verification_status': 'unverified'})
        successes = 0
        for limit in (1200, 1800, 3000):
            with self.subTest(limit=limit):
                try:
                    data, visible, _ = self.project(context, limit)
                except AgentError as exc:
                    self.assertEqual(str(exc), 'evidence_projection_base_exceeds_limit')
                    continue
                successes += 1
                state = data['candidate_state']
                self.assertEqual(state['candidate_sha256'], 'd' * 64)
                self.assertEqual(state['target_build'], 'unverified')
                self.assertEqual(state['modified_paths_total'], 2)
                self.assertEqual(state['modified_paths_omitted'], 2 - len(state['modified_paths']))
                overview = data['candidate_overview']
                shown = [] if overview is None else [change['path'] for change in overview['changes']]
                self.assertEqual(state['modified_paths'], shown)
                self.assertTrue(all(path in paths for path in shown))
                self.assertNotIn('长路径', json.dumps(data, ensure_ascii=False))
                self.assertEqual(visible, [])
        self.assertGreater(successes, 0)

    def test_impossible_base_is_rejected_with_explicit_error(self):
        context = self.context(False)
        with self.assertRaisesRegex(AgentError, '^evidence_projection_base_exceeds_limit$'):
            context.project(100, 0)

    def test_native_calls_and_outputs_are_kept_or_omitted_as_one_group(self):
        context = self.context(False)
        items = []
        for call_id in ('one', 'two'):
            items.extend([{'type': 'function_call', 'call_id': call_id, 'name': 'inspect_impact',
                           'arguments': '{}'}, {'type': 'function_call_output', 'call_id': call_id,
                                               'output': json.dumps({'ok': True, 'note': 'x' * 400})}])
        context.append_group(items, [{'ok': True}])
        _, _, history = self.project(context, 18000, 1)
        selected = history[1:]
        self.assertIn(selected, ([], items))
        self.assertEqual({item['call_id'] for item in selected if item['type'] == 'function_call'},
                         {item['call_id'] for item in selected if item['type'] == 'function_call_output'})
        context.append_group([{'type': 'function_call', 'call_id': 'large', 'name': 'inspect_impact',
                               'arguments': '{}'}, {'type': 'function_call_output', 'call_id': 'large',
                               'output': json.dumps({'note': 'x' * 30000})}], [{'ok': True}])
        _, _, history = self.project(context, 6000, 1)
        self.assertEqual(history[1:], [])

    def test_analysis_and_candidate_locations_never_authorize_source_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'repo/input').mkdir(parents=True)
            text = b'int value = 1;\n'
            (root / 'repo/input/value.c').write_bytes(text)
            tools = SourceTools(root / 'repo', root / 'state')
            context = self.context(False)
            context.set_candidate(tools.candidate())
            self.observe(context, 'inspect_impact', {'related_sites': [{
                'path': 'input/value.c', 'sha256': digest(text), 'offset': 0,
                'content': text.decode()}], 'warnings': [], 'source_observed': False})
            data, visible, _ = self.project(context, 12000)
            self.assertIn('inspect_impact', data['recent_findings'])
            self.assertEqual(visible, [])
            context.restrict_observations(tools, visible)
            self.assertEqual(tools._observed, {})
            with self.assertRaises(AgentError):
                tools.apply_edits([{'kind': 'edit', 'path': 'input/value.c',
                    'expected_sha256': digest(text), 'old_text': 'value = 1',
                    'new_text': 'value = 2', 'reason': 'Synthetic authority check'}])
            self.assertEqual((root / 'repo/input/value.c').read_bytes(), text)

    def test_projection_does_not_mutate_checkpoint_and_restored_display_is_identical(self):
        context = self.context()
        result = {'related_sites': [{'path': f'input/site{i}.c', 'text': 'complete ' * 15}
                                   for i in range(30)], 'warnings': []}
        for offset in (0, 10, 20):
            self.observe(context, 'inspect_impact', result, offset, 10)
        state = json.loads(json.dumps(context.export()))
        data, _, _ = self.project(context, 12000)
        after = json.loads(json.dumps(context.export()))
        for key in ('findings', 'candidate', 'sources', 'groups'):
            self.assertEqual(after[key], state[key])
        restored = EvidenceContext.restore(state)
        resumed_data, _, _ = self.project(restored, 12000)
        self.assertEqual(resumed_data, data)
        full, _, _ = self.project(context, 100000)
        full_scan = self.scan(full)
        self.assertGreaterEqual(full_scan['display']['shown_entries'],
                                self.scan(data)['display']['shown_entries'])
        self.assert_display_counts(full_scan)
        retained_scan = context.findings.projected()['inspect_impact']['scans'][0]
        self.assertEqual(retained_scan['related_sites'], result['related_sites'])
        self.assertTrue(retained_scan['retained_entries_complete'])

    def test_candidate_switch_and_invalidation_remove_previous_display(self):
        context = self.context()
        self.observe(context, 'inspect_impact', {'related_sites': [{'path': 'input/old.c'}],
                                              'warnings': []})
        context.set_candidate({'candidate_sha256': 'z' * 64, 'modified_paths': [],
                               'changes': [], 'diff': ''})
        data, _, _ = self.project(context, 14000)
        self.assertNotIn('inspect_impact', data['recent_findings'])
        self.assertEqual(data['analysis_display']['retained_scans'], 0)
        self.assertIsNone(data['candidate_overview'])
        self.assertEqual(data['candidate_state']['candidate_sha256'], 'z' * 64)
        self.observe(context, 'inspect_impact', {'related_sites': [{'path': 'input/current.c'}],
                                              'warnings': []})
        context.invalidate(['input/changed.c'])
        data, _, _ = self.project(context, 14000)
        self.assertNotIn('inspect_impact', data['recent_findings'])
        self.assertEqual(data['analysis_display']['retained_scans'], 0)


if __name__ == '__main__':
    unittest.main()
