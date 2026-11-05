"""Reject unchanged source before repacking or invoking any host command."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import formal_case_validation as host


class DeliveryEligibilityTests(unittest.TestCase):
    def test_unchanged_tree_is_rejected_before_replay_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('original', 'candidate'):
                (root/name/'input').mkdir(parents=True)
                (root/name/'input/value.c').write_bytes(b'int value = 1;\n')
            with patch('subprocess.run', side_effect=AssertionError('No host command expected')):
                with self.assertRaisesRegex(ValueError, 'no_net_source_change'):
                    host.clean_replay(root/'original', root/'candidate', root/'audit')
            self.assertFalse((root/'audit').exists())

    def test_zero_change_report_is_rejected_before_source_repack(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'work/repo/input').mkdir(parents=True)
            with patch('subprocess.run', side_effect=AssertionError('No repack command expected')):
                with self.assertRaisesRegex(ValueError, 'no_net_source_change'):
                    host.source_roundtrip(root, root/'out', [])
            self.assertFalse((root/'out').exists())
