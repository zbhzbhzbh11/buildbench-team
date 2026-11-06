import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import case_catalog as catalog
from tools.evident_eval import hosted_round_log as logs
from tools.evident_eval.website_r1_inputs import _lines


class HostedRoundLogTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.original = self.root / 'original.log'
        self.destination = self.root / 'input'

    def source(self, content):
        self.original.write_bytes(content)
        return {'path': str(self.original), 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()}

    def test_full_file_preserves_immutable_bytes_and_identity(self):
        content = b'one\ncompile.c:1: error: expected\nlast\n'
        original = self.source(content)
        result = logs.prepare_initial_log(original, self.destination, max_agent_bytes=256)
        self.assertEqual(self.destination.joinpath('initial-build.log').read_bytes(), content)
        self.assertEqual(result['original'], original)
        self.assertEqual(result['Agent_input']['sha256'], original['sha256'])
        self.assertEqual(result['Agent_access']['scope'], 'full_input')
        self.assertFalse(result['excerpted'])
        self.assertEqual(catalog.read(self.destination / 'log-input.json'), result)
        with self.assertRaisesRegex(ValueError, 'preserve_existing_log_input'):
            logs.prepare_initial_log(original, self.destination, max_agent_bytes=256)

    def test_oversize_requires_explicit_excerpt_mode_and_keeps_first_error(self):
        content = (
            b'build output\n' * 1500 + b'unit.cc:71: Failure\n' +
            b'continued output\n' * 1500 + b'tail.c:9: error: tail\n'
        )
        original = self.source(content)
        with self.assertRaisesRegex(ValueError, 'original_log_exceeds_selected_Agent_limit'):
            logs.prepare_initial_log(original, self.destination, max_agent_bytes=4096)
        self.assertFalse(self.destination.exists())
        result = logs.prepare_initial_log(original, self.destination, max_agent_bytes=4096, allow_excerpt=True)
        delivered = (self.destination / 'initial-build.log').read_text(encoding='utf-8')
        self.assertIn('Agent log tools read this excerpt only', delivered)
        self.assertIn('1501: unit.cc:71: Failure', delivered)
        self.assertLessEqual(result['Agent_input']['bytes'], 4096)
        self.assertEqual(result['first_explicit_error_original_line'], 1501)
        self.assertEqual(result['original'], original)
        self.assertEqual(result['Agent_access']['scope'], 'excerpt_only')
        self.assertEqual(result['Agent_access']['line_numbering'], 'physical_excerpt_lines')
        self.assertTrue(result['excerpted'])
        self.assertEqual(self.original.read_bytes(), content)

    def test_different_source_bytes_never_publish_the_excerpt(self):
        original = self.source(b'test.c:1: error: retained\n' * 1000)
        wrong = {**original, 'sha256': '0' * 64}
        with self.assertRaisesRegex(ValueError, 'frozen_original_log_identity_changed'):
            logs.prepare_initial_log(wrong, self.destination, max_agent_bytes=4096, allow_excerpt=True)
        self.assertFalse((self.destination / 'initial-build.log').exists())
        self.assertFalse((self.destination / 'log-input.json').exists())

    def test_exact_stat_and_absolute_raw_budget_gate_before_streaming(self):
        original = self.source(b'one\ntwo\nthree\n')
        with patch.object(logs, 'MAX_ORIGINAL_LOG_BYTES', 8):
            with self.assertRaisesRegex(ValueError, 'original_log_exceeds_Runner_input_limit'):
                logs.prepare_initial_log(original, self.destination, max_agent_bytes=8, allow_excerpt=True)
        with self.assertRaisesRegex(ValueError, 'frozen_original_log_size_changed'):
            logs.prepare_initial_log({**original, 'bytes': 7}, self.destination, max_agent_bytes=256)
        self.assertFalse(self.destination.exists())

    def test_excerpt_stream_stops_at_frozen_byte_bound_if_input_grows(self):
        self.source(b'one\ntwo\nthree\n')
        rows = _lines(self.original, hashlib.sha256(), expected_bytes=4)
        self.assertEqual(next(rows)['line'], 1)
        with self.assertRaisesRegex(ValueError, 'log_stream_size_exceeded'):
            next(rows)
