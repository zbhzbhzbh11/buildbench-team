import hashlib
import tempfile
import unittest
from pathlib import Path
from tools.validation.failure_evidence import summarize_failure


class FailureEvidenceTests(unittest.TestCase):
    def summarize(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'build.log'
            p.write_bytes(text.encode('utf-8'))
            result = summarize_failure(p, 'candidate', 1)
            self.assertEqual(result['log_sha256'], hashlib.sha256(p.read_bytes()).hexdigest())
            return result

    def test_recovered_download_does_not_hide_compile(self):
        r = self.summarize('error: download 404\nmirror download done\nExecuting(%build): /bin/sh\na.cc:12: error: too few arguments to wlr_create\nerror: Bad exit status (%build)\n')
        self.assertEqual(r['stage'], '%build')
        self.assertIn('wlr_create', r['error_groups'][0]['text'])
        self.assertNotIn('404', r['error_groups'][0]['text'])

    def test_patch_and_test_context(self):
        r = self.summarize('Executing(%prep):\nApplying crypto.patch\npatching file engine.py\nHunk #1 FAILED at 14\nBad exit status (%prep)')
        self.assertIn('crypto.patch', r['error_groups'][0]['text'])
        self.assertIn('engine.py', r['error_groups'][0]['text'])
        r = self.summarize('Executing(%check):\nFAILED tests/test_api.py::test_contract\nAssertionError: wrong return\nBad exit status (%check)')
        self.assertIn('test_contract', r['error_groups'][0]['text'])

    def test_unknown_does_not_guess_from_exit_code(self):
        self.assertEqual(self.summarize('something stopped')['stage'], 'unknown')

    def test_bounded_summary_preserves_raw_hash(self):
        r = self.summarize('Executing(%build):\n' + '\n'.join('error: ' + 'x' * 8000 for _ in range(12)))
        self.assertLessEqual(len(r['error_groups']), 8)
        self.assertLessEqual(sum(len(x['text']) for x in r['error_groups']), 30000)
        self.assertTrue(r['truncated'])
