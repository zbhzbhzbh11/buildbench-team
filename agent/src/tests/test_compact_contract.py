"""Wire size and validation regressions for the formal action contract."""
from __future__ import annotations

from copy import deepcopy
import json
import unittest

from src.providers import Provider, _validate
from src.tool_registry import specs


def provider(provider_id='deepseek', strict=False):
    return Provider('https://example.test/v1', 'synthetic-key', 'synthetic',
                    provider_id=provider_id, protocol='responses', mode='native',
                    parameters={'strict': True} if strict else {}, tool_specs=specs())


def diagnosis():
    return {'stage': 'package', 'log_lines': [12], 'hypothesis': 'Observed package failure',
            'supporting_evidence': ['line 12'], 'opposing_evidence': [],
            'missing_information': [], 'next_step': 'Propose a justified candidate',
            'source_evidence': [{'path': 'input/debian/rules', 'sha256': 'a' * 64,
                                 'offset': 0, 'end_offset': 16}],
            'hypothesis_status': 'supported', 'next_action': 'candidate',
            'gaps': [{'id': 'g1', 'question': 'Which rule caused the error?',
                      'target': {'tool': 'read_file', 'path': 'input/debian/rules',
                                 'offset': 0, 'limit': 16},
                      'expected_discriminator': 'The failing rule', 'status': 'answered',
                      'resolution': 'The rule is in the observed range'}],
            'candidate_plan': {'changes': [{'kind': 'edit', 'path': 'input/debian/rules',
                                           'sha256': 'a' * 64, 'old_text': 'old rule',
                                           'mechanism': 'Preserve the intended behavior'}],
                               'behavior_change': 'Correct the invocation',
                               'expected_effect': 'Reach the intended tool',
                               'risks': 'Build remains unverified', 'unresolved': []}}


class CompactContractTests(unittest.TestCase):
    def test_real_native_wire_contract_stays_within_compact_budget(self):
        # Reintroducing verbose duplicated declarations spends this per-round
        # input budget before any package evidence can be transmitted.
        # Includes list_files gap evidence: its uncompressed equivalent is
        # larger than the earlier eight-tool registry without that capability.
        for provider_id, strict, maximum in [('deepseek', False, 16000),
                                             ('openai', True, 20500)]:
            with self.subTest(provider=provider_id, strict=strict):
                p = provider(provider_id, strict)
                wire = json.loads(p.prepare('', [], 4096))
                tool_bytes = len(json.dumps(wire['tools'], ensure_ascii=False,
                                            separators=(',', ':')).encode('utf-8'))
                self.assertLessEqual(tool_bytes, maximum)
                self.assertEqual(wire['max_output_tokens'], 4096)
                self.assertEqual(len(wire['tools']), 8)

    def test_list_files_gap_supports_default_and_bounded_prefix_pagination(self):
        p = provider()
        for prefix in ('', 'input/debian'):
            with self.subTest(prefix=prefix):
                gap = {'id': 'g-files', 'question': 'Which source contains the failing rule?',
                       'target': {'tool': 'list_files', 'prefix': prefix, 'offset': 0,
                                  'limit': 20}, 'expected_discriminator': 'The source path',
                       'status': 'open'}
                record = diagnosis()
                record['next_action'] = 'fill_gap'
                record['gaps'] = [gap]
                try:
                    accepted = p.validate_action('record_diagnosis', {'diagnosis': record})
                except ValueError as exc:
                    self.fail(f'valid list_files gap was rejected: {exc}')
                self.assertEqual(accepted, {'action': 'record_diagnosis', 'diagnosis': record})
                args = {'offset': 0, 'limit': 20,
                        'evidence': {'gap_id': 'g-files', 'reason': 'Locate relevant source',
                                     'new_gap': gap}}
                if prefix:
                    args['prefix'] = prefix
                self.assertEqual(p.validate_action('list_files', args),
                                 {'action': 'list_files', **args})

    def test_list_files_gap_rejects_invalid_prefix_bounds_and_evidence(self):
        p = provider()
        for key, value in [('prefix', 1), ('prefix', 'x' * 1201), ('offset', -1),
                           ('offset', True), ('limit', 0), ('limit', 10000001),
                           ('extra', 'unsupported')]:
            with self.subTest(field=key):
                gap = {'id': 'g-files', 'question': 'Find the source',
                       'target': {'tool': 'list_files', 'prefix': '', 'offset': 0,
                                  'limit': 20}, 'expected_discriminator': 'The source path',
                       'status': 'open'}
                gap['target'][key] = value
                with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
                    p.validate_action('list_files', {'evidence': {
                        'gap_id': 'g-files', 'reason': 'Locate relevant source', 'new_gap': gap}})
        for evidence in ({'reason': 'Locate source'}, {'gap_id': 'g-files', 'reason': ''},
                         {'gap_id': 'g-files', 'reason': 'Locate source', 'extra': 1}):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(
                    ValueError, 'invalid_tool_parameters'):
                p.validate_action('list_files', {'evidence': evidence})

    def test_all_existing_diagnosis_and_inline_evidence_fields_remain_accepted(self):
        p = provider()
        record = diagnosis()
        self.assertEqual(p.validate_action('record_diagnosis', {'diagnosis': record}),
                         {'action': 'record_diagnosis', 'diagnosis': record})
        edit = {'kind': 'edit', 'path': 'input/debian/rules', 'reason': 'Observed failure',
                'expected_sha256': 'a' * 64, 'old_text': 'old rule', 'new_text': 'new rule',
                'content': 'retained optional content', 'executable': False}
        self.assertEqual(p.validate_action('apply_edits', {'edits': [edit], 'diagnosis': record}),
                         {'action': 'apply_edits', 'edits': [edit], 'diagnosis': record})
        for name, args in [('read_file', {'path': 'input/debian/rules', 'offset': 0, 'limit': 16}),
                           ('search_text', {'query': 'rule', 'pattern': 'rules'}),
                           ('read_log_window', {'start': 12, 'count': 1}),
                           ('search_knowledge', {'query': 'rule', 'stage': 'package', 'limit': 1})]:
            with self.subTest(tool=name):
                gap = deepcopy(record['gaps'][0])
                gap['status'] = 'open'
                args['evidence'] = {'gap_id': 'g1', 'reason': 'Resolve the observed gap',
                                    'new_gap': gap}
                self.assertEqual(p.validate_action(name, args), {'action': name, **args})

    def test_legacy_arguments_and_omitted_list_prefix_keep_defaults(self):
        p = provider()
        record = {key: value for key, value in diagnosis().items() if key in
                  ('stage', 'log_lines', 'hypothesis', 'supporting_evidence',
                   'opposing_evidence', 'missing_information', 'next_step')}
        for name, args in [('list_files', {}), ('read_file', {'path': 'input/a.c'}),
                           ('record_diagnosis', {'diagnosis': record}),
                           ('apply_edits', {'edits': [{'kind': 'create', 'path': 'input/a.c',
                                                       'reason': 'Create observed missing source'}]}),
                           ('finish', {})]:
            with self.subTest(tool=name):
                self.assertEqual(p.validate_action(name, args), {'action': name, **args})

    def test_nested_enums_bounds_and_extra_fields_still_refuse_invalid_arguments(self):
        p = provider()
        cases = [('stage', 'build'), ('stage', True), ('hypothesis_status', 'verified'),
                 ('next_action', 'build'), ('log_lines', list(range(101))),
                 ('hypothesis', 'x' * 4001), ('supporting_evidence', ['x'] * 51),
                 ('extra', 'unexpected')]
        for key, value in cases:
            with self.subTest(field=key, value_type=type(value).__name__):
                record = diagnosis()
                record[key] = value
                with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
                    p.validate_action('record_diagnosis', {'diagnosis': record})
        for key, value in [('status', 'done'), ('id', ''), ('id', 'x' * 41),
                           ('question', ''), ('resolution', 'x' * 1201), ('extra', 1)]:
            with self.subTest(gap_field=key):
                gap = deepcopy(diagnosis()['gaps'][0])
                gap[key] = value
                with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
                    p.validate_action('read_file', {'path': 'input/a.c', 'evidence': {
                        'gap_id': 'g1', 'reason': 'Resolve gap', 'new_gap': gap}})
        for key, value in [('tool', 'shell'), ('tool', 1), ('offset', -1),
                           ('offset', True), ('limit', 0), ('limit', 10000001),
                           ('path', ''), ('extra', 1)]:
            with self.subTest(target_field=key):
                gap = deepcopy(diagnosis()['gaps'][0])
                gap['target'][key] = value
                with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
                    p.validate_action('search_text', {'query': 'rule', 'evidence': {
                        'gap_id': 'g1', 'reason': 'Resolve gap', 'new_gap': gap}})
        with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
            p.validate_action('apply_edits', {'edits': [{'kind': 'delete', 'path': 'input/a.c',
                                                        'reason': 'unsupported'}]})

    def test_strict_nullable_optionals_roundtrip_without_changing_required_fields(self):
        p = provider('openai', True)
        tools = {tool['name']: tool['parameters'] for tool in
                 json.loads(p.prepare('', [], 4096))['tools']}
        args = {'path': 'input/a.c', 'offset': None, 'limit': None, 'evidence': None}
        _validate(args, tools['read_file'])
        batch = p.parse({'status': 'completed', 'output': [{'type': 'function_call',
                         'id': 'item-1', 'call_id': 'call-1', 'name': 'read_file',
                         'arguments': json.dumps(args)}]})
        self.assertIsNone(batch.error)
        self.assertEqual(batch.calls[0].decision, {'action': 'read_file', 'path': 'input/a.c'})
        with self.assertRaisesRegex(ValueError, 'invalid_tool_parameters'):
            _validate({**args, 'path': None}, tools['read_file'])


if __name__ == '__main__':
    unittest.main()
