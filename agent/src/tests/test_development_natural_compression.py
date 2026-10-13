"""Natural budget-triggered compaction through the unmocked Controller chain."""
import json
import os
from pathlib import Path
import unittest

from src.common import digest, write_json
from src.tests import test_runtime as runtime_fixture
from src.tests.test_development_context_visibility import OBSERVED_LOG, OBSERVED_PATHS


class DevelopmentNaturalCompressionTests(unittest.TestCase):
    def test_actual_39_path_and_log_receipts_survive_natural_level_two_request(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.file.unlink()
        for path in OBSERVED_PATHS:
            target = fixture.root / 'work/repo' / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'observed source\n')
        lines = ['ordinary build output\n'] * 1125
        for raw in OBSERVED_LOG.splitlines():
            number, text = raw.split(':', 1)
            # Keep the exact original log text after its display-only numbering.
            lines[int(number)-1] = text[1:] + '\n'
        (fixture.root / 'input/initial-build.log').write_bytes(''.join(lines).encode('utf-8'))
        envelope = {'usage': {'prompt_tokens': 45000, 'completion_tokens': 20},
            'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant', 'content': None,
                'tool_calls': [{'type': 'function', 'id': 'log-first', 'function': {'name': 'read_log_window',
                    'arguments': json.dumps({'start': 1039, 'count': 60})}},
                    {'type': 'function', 'id': 'files-second', 'function': {'name': 'list_files', 'arguments': '{}'}}]}}]}

        def first_source(history):
            facts = json.loads(history[0]['content'])
            paths = facts['discovered_file_paths']
            self.assertIn('input/debian/libbpp-raa4.symbols.amd64', paths)
            self.assertIn('input/debian/rules', paths)
            self.assertFalse(any('/.pc/' in path for path in paths))
            logs = ''.join(window['text'] for window in facts['initial']['log_windows'])
            for line in ('1047: dpkg-gensymbols: error:', '1048: dpkg-gensymbols: warning:',
                         '1082: make: *** [debian/rules:8: binary] Error 25'):
                self.assertIn(line, logs)
            self.assertEqual(facts['budget']['remaining_tokens'], 34980)
            self.assertEqual(facts['budget']['allowed_tools'], ['read_file', 'record_diagnosis', 'finish'])
            self.assertEqual(facts['repair_workflow']['expected_next_actions'], facts['budget']['allowed_tools'])
            self.assertEqual(facts['repair_workflow']['first_source_execution']['targets'][0]['path'],
                'input/debian/libbpp-raa4.symbols.amd64')
            return {'action': 'read_file', 'path': 'input/debian/libbpp-raa4.symbols.amd64'}

        report, provider, ledger = fixture.run_script([
            {'raw_envelope': envelope}, first_source,
            {'action': 'finish', 'message': 'Current source observed; no candidate; target build not run.'}],
            protocol_profile='deepseek', native_chat=True, checkpoint_rounds=1, max_attempts=8)
        request = report['requests'][1]
        self.assertEqual(request['adjustments'][0]['level'], 0)
        self.assertEqual(request['adjustments'][-1]['level'], 2)
        self.assertEqual(request['level'], 2)
        wire = json.loads(provider.bodies[1])
        self.assertEqual(request['body_sha256'], digest(provider.bodies[1]))
        self.assertEqual(request['input_bytes'], len(provider.bodies[1]))
        self.assertEqual(request['reserved_tokens'], len(provider.bodies[1]) + 512 + request['max_output'])
        self.assertLessEqual(request['reserved_tokens'], 34980)
        self.assertTrue(request['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertLessEqual(request['finish_capacity']['normal_and_finish_reserved_tokens'], 34980)
        self.assertEqual([item['function']['name'] for item in wire['tools']], ['read_file', 'record_diagnosis', 'finish'])
        self.assertEqual(report['progress'][0]['new_files'], 39)
        self.assertGreater(report['progress'][0]['new_log_lines'], 0)
        self.assertEqual(report['http_attempts'], 3)
        self.assertEqual(ledger.summary()['attempts'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['source_versions']['input/debian/libbpp-raa4.symbols.amd64'], digest(b'observed source\n'))
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertEqual(report['target_validation'], 'not_run')
        # Optional evidence contains the exact frozen wire and full receipts.
        destination = os.environ.get('BUILD_BENCH_NATURAL_EVIDENCE_DIR')
        if destination:
            target = Path(destination)
            target.mkdir(parents=True, exist_ok=True)
            for index, body in enumerate(provider.bodies, 1):
                (target / f'{index:02d}.request.json').write_bytes(body)
            write_json(target / 'report.json', report)
            (target / 'history.json').write_bytes((fixture.output / 'history.json').read_bytes())


if __name__ == '__main__':
    unittest.main()
