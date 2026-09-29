from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fixed_regression import SuiteError, definitions, load, safe_relative  # noqa: E402


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class FixedRegressionTests(unittest.TestCase):
    def test_safe_relative_rejects_traversal(self):
        for path in ("../secret", "a/../secret", "/absolute", "a\\b", "a//b", ""):
            with self.subTest(path=path), self.assertRaises(SuiteError):
                safe_relative(path)

    def test_24_case_archive_and_drift_detection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "dataset.zip"
            suite_path = root / "suite.json"
            cases = []
            contents = {}
            for index in range(24):
                direction = "aarch64-to-x86_64" if index < 12 else "x86_64-to-aarch64"
                case_id = f"case-{index:02d}"
                source = f"payload-{index}".encode()
                source_sha = hashlib.sha256(source).hexdigest()
                base = f"test-dataset/cases/{direction}/{case_id}/"
                case = {
                    "case_id": case_id,
                    "platform": {"direction": direction, "series": "test"},
                    "package": {"name": case_id},
                    "paths": {"source_input": "source/input", "target_failure_log": "logs/failure.log",
                              "source_input_checksums": "checksums/source.json"},
                    "integrity": {"source_input_aggregate_sha256": source_sha},
                }
                checksums = {"algorithm": "sha256", "case_id": case_id,
                             "source_input_dir": "source/input", "aggregate_sha256": source_sha,
                             "files": [{"path": "source.tar", "bytes": len(source), "sha256": source_sha}]}
                cases.append(case)
                contents[base + "case.json"] = encoded(case)
                contents[base + "logs/failure.log"] = b"error: target build failed\n"
                contents[base + "checksums/source.json"] = encoded(checksums)
                contents[base + "source/input/source.tar"] = source
            manifest = {"schema_version": "buildbench.development-manifest.v0.1",
                        "dataset": "test-dataset", "case_count": 24,
                        "direction_counts": {"aarch64-to-x86_64": 12, "x86_64-to-aarch64": 12},
                        "cases": cases}
            manifest_raw = encoded(manifest)
            contents["test-dataset/manifest.json"] = manifest_raw
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for name, data in contents.items():
                    archive.writestr(name, data)
            suite = {"schema_version": "buildbench.fixed-regression.1", "dataset": "test-dataset",
                     "archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
                     "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
                     "full_case_count": 24, "direction_counts": manifest["direction_counts"],
                     "daily_case_ids": [case["case_id"] for case in cases]}
            suite_path.write_bytes(encoded(suite))
            self.assertEqual(len(load(archive_path, suite_path, verify_source=True)[1]), 24)
            suite["daily_case_ids"][0] = suite["daily_case_ids"][1]
            with self.assertRaisesRegex(SuiteError, "24 unique"):
                definitions(suite, manifest)
            suite["daily_case_ids"][0] = "case-00"
            suite_path.write_bytes(encoded(suite))
            with archive_path.open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaisesRegex(SuiteError, "ZIP SHA-256 changed"):
                load(archive_path, suite_path)


if __name__ == "__main__":
    unittest.main()
