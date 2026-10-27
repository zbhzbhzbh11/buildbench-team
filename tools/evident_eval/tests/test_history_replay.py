import json
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import history_replay as h
from tools.evident_eval.source import sha


class HistoryReplayTests(unittest.TestCase):
    def test_unknown_format_preserves_pending_and_original_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);receipt=root/'raw.json';receipt.write_text('{"schema":"unknown","status":"passed"}')
            before=receipt.read_bytes()
            value=h.legacy_sample(receipt,None)
            self.assertEqual(value['diagnosis']['category'],'undetermined')
            self.assertEqual(receipt.read_bytes(),before)

    def test_saved_official_pass_checks_artifact_bytes_and_ignores_historical_log_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);out=root/'validator-output';(out/'artifacts').mkdir(parents=True)
            artifact=out/'artifacts/pkg.deb';artifact.write_bytes(b'package')
            (out/'build.log').write_text('old Segmentation fault\n[build-case] [event] {"event":"stage","stage":"completed","state":"completed"}\n')
            (root/'receipt.json').write_text(json.dumps(dict(case_id='case-a',path_kind='unmodified_official_run_sh',
                check_exit_code=0,build_exit_code=0)))
            (out/'build-result.json').write_text(json.dumps(dict(case_id='case-a',status='succeeded',build_exit_code=0,
                artifact_validation_passed=True,artifacts=[dict(path='artifacts/pkg.deb',size_bytes=7,sha256=sha(artifact))])))
            (out/'build-diagnostics.json').write_text(json.dumps(dict(case_id='case-a',status='succeeded',
                execution=dict(stage='completed',launched=True,reached_real_build=True),dependency_preflight=dict(passed=True))))
            result=h.official_sample(root)
            self.assertEqual(result['diagnosis']['category'],'passed')
            artifact.write_bytes(b'changed')
            result=h.official_sample(root)
            self.assertEqual(result['diagnosis']['category'],'undetermined')
            self.assertTrue(result['diagnosis']['uncertainties'])


if __name__=='__main__':unittest.main()
