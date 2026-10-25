"""Original classifier and footer compared through the explicit layered seam."""
import hashlib,json,pathlib,unittest
class OfficialStatus(unittest.TestCase):
    def test_B04_B07_target_exit_reaches_real_classifier(self):
        from tools.evident_eval.tests.test_layered_diagnostics import PinnedCliPipeline
        PinnedCliPipeline('test_real_classifier_footer_and_freeze_precede_cleanup').debug()
    def test_pinned_runtime_bytes_are_unchanged(self):
        root=pathlib.Path(__file__).parent/'fixtures/official_runtime'
        for path,digest in json.loads((root/'provenance.json').read_text())['files'].items():
            self.assertEqual(hashlib.sha256((root/path).read_bytes()).hexdigest(),digest)