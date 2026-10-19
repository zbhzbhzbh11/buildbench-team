"""Original v35 policy tests are retained in Git77b3075.

v37 removes advisory checkpoints and the blanket editor symbols veto.
The replacement behavior is covered by test_simple_policy and host quality tests.
Diagnostic log behavior is unchanged.
"""
import pathlib
import tempfile
import unittest
from src.debian_tools import log_excerpt


class CausalLogContext(unittest.TestCase):
    def excerpt(self, lines):
        with tempfile.TemporaryDirectory() as temporary:
            path = pathlib.Path(temporary) / 'build.log'
            path.write_text('\n'.join(lines) + '\n')
            return log_excerpt(path)

    def test_hidden_link_diagnostic_precedes_generic_final_link_failure(self):
        result = self.excerpt(['compile complete',
            '/usr/bin/ld: app: hidden symbol `helper` in libcompiler.a(x.o) is referenced by DSO',
            '/usr/bin/ld: final link failed: bad value', 'make: *** Error 2'])
        self.assertEqual(result['first_error']['line'], 2)
        self.assertIn('hidden symbol', result['first_error']['text'])

    def test_warning_and_setup_probe_do_not_displace_explicit_build_error(self):
        result = self.excerpt(['dpkg-source: warning: failed to verify signature on ./fixture.dsc',
            '/var/lib/dpkg/info/base-files.postinst: helper: not found', 'compilation succeeded',
            'dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file',
            'make: *** Error 2'])
        self.assertEqual(result['first_error']['line'], 4)
        self.assertIn('warning: failed to verify', result['excerpt'])
        self.assertIn('helper: not found', result['excerpt'])

    def test_not_found_remains_failure_evidence_without_explicit_error(self):
        result = self.excerpt(['setup', 'compiler: not found'])
        self.assertEqual(result['first_error']['line'], 2)

    def test_missing_compiler_is_not_displaced_by_make_wrapper(self):
        result = self.excerpt(['compiler: not found', 'make: *** Error 127'])
        self.assertEqual(result['first_error']['line'], 1)

    def test_zero_error_test_summary_is_not_a_failure(self):
        result = self.excerpt(['# PASS: 80', '# FAIL: 0', '# ERROR: 0'])
        self.assertIsNone(result['first_error'])

    def test_signature_warning_alone_is_not_an_error(self):
        result = self.excerpt(['dpkg-source: warning: failed to verify signature on ./fixture.dsc', 'build done'])
        self.assertIsNone(result['first_error'])


if __name__ == '__main__': unittest.main()
