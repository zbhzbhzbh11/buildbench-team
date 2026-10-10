from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.common import AgentError
from src.source_tools import SourceTools


class PathRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        (self.repo / "input/debian").mkdir(parents=True)
        (self.repo / "input/src").mkdir()
        (self.repo / "input/debian/rules").write_bytes(b"all:\n\tmake build\n")
        (self.repo / "input/src/a.py").write_bytes(b"value = 1\n")
        (self.repo / "outside.py").write_bytes(b"secret = 9\n")
        workspace = SimpleNamespace(repo=self.repo, prefix="input")
        self.tools = SourceTools(workspace, self.root / "output")

    def test_default_and_legal_listing_prefixes_remain_usable(self):
        expected = ["input/debian/rules", "input/src/a.py"]
        for arguments in ({}, {"prefix": ""}, {"prefix": "input"}, {"prefix": "input/"}):
            with self.subTest(arguments=arguments):
                result = self.tools.list_files(**arguments)
                self.assertEqual([entry["path"] for entry in result["files"]], expected)
        self.assertEqual(self.tools.list_files(prefix="input/debian/")["total"], 1)

    def test_wrong_listing_prefix_reports_prefix_and_executable_default_recovery(self):
        for prefix in ("source/input", "work/repo", "source/input/debian"):
            with self.subTest(prefix=prefix), self.assertRaises(AgentError) as rejected:
                self.tools.list_files(prefix=prefix)
            facts = getattr(rejected.exception, "refusal", {})
            self.assertEqual(facts.get("error_code"), "source_path_outside_prefix")
            self.assertEqual(facts.get("field"), "prefix")
            self.assertEqual(facts.get("allowed_prefix"), "input")
            self.assertEqual(facts.get("example_prefix"), "input/")
            self.assertEqual(facts.get("recovery"), {"tool": "list_files", "arguments": {}})
            self.assertTrue(facts.get("retryable"))
            self.assertNotIn(prefix, json.dumps(facts))
            recovered = self.tools.list_files(**facts["recovery"]["arguments"])
            self.assertEqual([entry["path"] for entry in recovered["files"]],
                             ["input/debian/rules", "input/src/a.py"])

    def test_wrong_read_path_reports_path_without_remapping_or_echoing_value(self):
        supplied = "source/input/DO_NOT_ECHO_SECRET_TOKEN.py"
        with self.assertRaises(AgentError) as rejected:
            self.tools.read_file(supplied)
        facts = getattr(rejected.exception, "refusal", {})
        self.assertEqual(facts.get("error_code"), "source_path_outside_prefix")
        self.assertEqual(facts.get("field"), "path")
        self.assertEqual(facts.get("allowed_prefix"), "input")
        self.assertNotIn("DO_NOT_ECHO_SECRET_TOKEN", str(rejected.exception) + json.dumps(facts))
        self.assertEqual(self.tools._observed, {})

    def test_invalid_and_protected_prefixes_keep_rejection_with_safe_recovery(self):
        for prefix, expected_code in (("../DO_NOT_ECHO_SECRET_TOKEN", "invalid_source_path"),
                                      ("input/../outside.py", "invalid_source_path"),
                                      ("input/.git/", "protected_path"),
                                      (".env/", "protected_path")):
            with self.subTest(prefix=prefix), self.assertRaises(AgentError) as rejected:
                self.tools.list_files(prefix=prefix)
            facts = getattr(rejected.exception, "refusal", {})
            self.assertEqual(facts.get("error_code"), expected_code)
            self.assertEqual(facts.get("field"), "prefix")
            self.assertEqual(facts.get("allowed_prefix"), "input")
            self.assertEqual(facts.get("recovery"), {"tool": "list_files", "arguments": {}})
            self.assertNotIn("DO_NOT_ECHO_SECRET_TOKEN", str(rejected.exception) + json.dumps(facts))
            self.assertNotIn("outside.py", [item["path"] for item in self.tools.list_files()["files"]])

    def test_invalid_and_protected_edit_paths_cannot_publish(self):
        for path, expected_code in (("input/../outside.py", "invalid_source_path"),
                                    ("work/repo/a.py", "source_path_outside_prefix"),
                                    ("input/.env", "protected_path"),
                                    ("input/task.json", "protected_path"),
                                    ("input/target-failure.log", "policy_rejected")):
            edit = {"kind": "create", "path": path, "content": "value = 2\n", "reason": "Compatibility"}
            with self.subTest(path=path), self.assertRaises(AgentError) as rejected:
                self.tools.apply_edits([edit])
            facts = getattr(rejected.exception, "refusal", {})
            self.assertEqual(facts.get("error_code"), expected_code)
            self.assertEqual(facts.get("field"), "edits.path")
        self.assertEqual((self.repo / "outside.py").read_bytes(), b"secret = 9\n")
        self.assertEqual((self.repo / "input/src/a.py").read_bytes(), b"value = 1\n")
        self.assertEqual(self.tools.candidate()["modified_paths"], [])
        self.assertFalse((self.repo / "input/task.json").exists())

    def test_missing_read_path_has_safe_discovery_recovery(self):
        with self.assertRaises(AgentError) as rejected:
            self.tools.read_file("input/DO_NOT_ECHO_SECRET_TOKEN.py")
        facts = getattr(rejected.exception, "refusal", {})
        self.assertEqual(facts.get("error_code"), "source_file_not_found")
        self.assertEqual(facts.get("field"), "path")
        self.assertEqual(facts.get("recovery"), {"tool": "list_files", "arguments": {}})
        self.assertNotIn("DO_NOT_ECHO_SECRET_TOKEN", str(rejected.exception) + json.dumps(facts))


if __name__ == "__main__":
    unittest.main()
