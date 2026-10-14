"""Initial diagnostic references are documented hints, never source evidence."""
import json
import unittest
from src.tests import test_runtime as fixture


class InitialReferencesTests(unittest.TestCase):
    def test_packaging_diff_and_reference_are_visible_without_an_extra_request(self):
        f = fixture.RuntimeTests(); f.setUp(); self.addCleanup(f.doCleanups)
        (f.root / 'input/initial-build.log').write_text(
            'dh_makeshlibs\ndpkg-gensymbols: error: some symbols disappeared; see diff output below\n'
            + ''.join(f'context {n}\n' for n in range(30))
            + '+#MISSING: 2.0# generic_private_symbol@Base 1.0\n')
        def finish(history):
            facts = json.loads(history[0]['content'])
            self.assertIn('+#MISSING: 2.0# generic_private_symbol', facts['initial']['log_windows'][0]['text'])
            refs = facts['initial']['diagnostic_references']['items']
            self.assertIn('debian-private-symbol-drift', [x['id'] for x in refs])
            self.assertEqual(facts['sources'], {})
            return {'action': 'finish', 'message': 'No source observed; no repair claimed'}
        report, _, _ = f.run_script([finish])
        self.assertIn('debian-private-symbol-drift', report['knowledge_ids_injected'])

    def test_disabled_retrieval_does_not_inject_references(self):
        f = fixture.RuntimeTests(); f.setUp(); self.addCleanup(f.doCleanups)
        (f.root / 'input/initial-build.log').write_text('dpkg-gensymbols: error: some symbols disappeared\n')
        def finish(history):
            self.assertNotIn('diagnostic_references', json.loads(history[0]['content'])['initial'])
            return {'action': 'finish', 'message': 'No candidate'}
        report, _, _ = f.run_script([finish], rag_enabled=False)
        self.assertEqual(report['knowledge_ids_injected'], [])
