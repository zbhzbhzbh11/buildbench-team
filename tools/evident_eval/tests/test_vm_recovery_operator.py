"""The operational freeze must bind the protection baseline, not reload trust."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class OperatorProtection(unittest.TestCase):
    def test_refreshing_old_file_and_its_baseline_cannot_bypass_frozen_identity(self):
        path=Path(__file__).resolve().parents[3]/'docs/evident-buildbench/posix-return-recover.py'
        spec=importlib.util.spec_from_file_location('operator_fixture',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'receipts').mkdir();old=root/'old.json';old.write_bytes(b'old')
            baseline=root/'receipts/protected-site-baseline.json'
            def write_baseline():baseline.write_bytes(json.dumps(dict(protected_files=[dict(path=str(old),sha256=hashlib.sha256(old.read_bytes()).hexdigest())])).encode())
            write_baseline();frozen_sha=hashlib.sha256(baseline.read_bytes()).hexdigest()
            with patch.object(module,'E',root):
                try:module.verify_protected(expected_baseline_sha=frozen_sha)
                except TypeError as error:self.fail('operator must accept the frozen baseline identity: '+str(error))
                old.write_bytes(b'new');write_baseline()
                with self.assertRaises(AssertionError):module.verify_protected(expected_baseline_sha=frozen_sha)


if __name__=='__main__':unittest.main()
