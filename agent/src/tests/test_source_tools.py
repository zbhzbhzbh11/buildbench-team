from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.common import AgentError, atomic_write
from src.policy_guard import editable

try:
    from src.source_tools import SourceTools
except ImportError:
    SourceTools = None


def sha(data):
    return hashlib.sha256(data).hexdigest()


class SourceToolTests(unittest.TestCase):
    def test_search_pages_grant_coverage_only_for_returned_matches(self):
        (self.repo / 'many.c').write_text(''.join(f'int key{i} = 0;\n' for i in range(50)), encoding='utf-8')
        first = self.tools.search_text('key', pattern='many.c', limit=3)
        self.assertEqual(len(first['matches']), 3)
        self.assertEqual(first['next_offset'], 3)
        ranges = self.tools._observed['many.c']['ranges']
        end = first['matches'][-1]['end_offset']
        self.assertFalse(any(right > end for left, right in ranges))
        second = self.tools.search_text('key', pattern='many.c', offset=3, limit=3)
        self.assertEqual(second['matches'][0]['line'], 4)
        self.assertEqual(second['next_offset'], 6)

    def test_directory_prefix_lists_only_matching_paths(self):
        (self.repo / 'build').mkdir()
        (self.repo / 'build' / 'Makefile').write_text('all:\n',encoding='utf-8')
        tools = SourceTools(self.repo,self.output)
        for prefix in ('build','build/'):
            result = tools.list_files(prefix=prefix)
            self.assertEqual([x['path'] for x in result['files']],['build/Makefile'])

    def setUp(self):
        self.assertIsNotNone(SourceTools, "Versioned source tools are not implemented")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        (self.repo / "a.py").write_bytes(b"value = 1\n")
        (self.repo / "b.c").write_bytes(b"int x = 1;\n")
        self.output = self.root / "output"
        self.tools = SourceTools(self.repo, self.output)

    def replace(self, path="a.py", content="value = 2\n"):
        page = self.tools.read_file(path)
        return {"kind": "replace", "path": path, "reason": "Repair incompatible constant",
                "expected_sha256": page["sha256"], "content": content}

    def local(self, path="a.py", old="1", new="2"):
        return {"kind": "edit", "path": path, "reason": "Repair incompatible constant",
                "expected_sha256": sha((self.repo / path).read_bytes()),
                "old_text": old, "new_text": new}

    def test_unicode_pages_use_codepoints_and_only_real_coverage(self):
        text = "甲🙂乙\r\n" + "z" * 9000
        (self.repo / "a.py").write_bytes(text.encode())
        first = self.tools.read_file("a.py", offset=0, limit=2)
        self.assertEqual(first["content"], "甲🙂")
        self.assertEqual(first["next_offset"], 2)
        self.assertEqual(first["total"], 9005)
        self.assertFalse(first["complete"])
        end = self.tools.read_file("a.py", offset=9005)
        self.assertEqual(end["content"], "")
        self.assertIsNone(end["next_offset"])
        with self.assertRaises(AgentError):
            self.tools.apply_edits([{**self.replace_unread(text), "content": "value = 2\n"}])

    def replace_unread(self, text):
        return {"kind": "replace", "path": "a.py", "reason": "Compatibility change",
                "expected_sha256": sha(text.encode()), "content": "value = 2\n"}

    def test_adjacent_pages_enable_complete_replacement(self):
        for offset, limit in [(4, 6), (0, 4)]:
            self.tools.read_file("a.py", offset, limit)
        result = self.tools.apply_edits([self.replace_unread("value = 1\n")])
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 2\n")
        self.assertEqual(result["modified_paths"], ["a.py"])

    def test_partial_read_allows_unique_observed_local_edit(self):
        self.tools.read_file("a.py", 8, 1)
        self.tools.apply_edits([self.local()])
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 2\n")

    def test_unobserved_and_duplicate_local_matches_are_rejected(self):
        with self.assertRaises(AgentError):
            self.tools.apply_edits([self.local()])
        (self.repo / "a.py").write_bytes(b"value = 1 + 1\n")
        self.tools.read_file("a.py")
        with self.assertRaises(AgentError):
            self.tools.apply_edits([self.local()])

    def test_stale_hash_and_observation_invalidated_after_write(self):
        before = self.tools.read_file("a.py")
        self.tools.apply_edits([self.local()])
        with self.assertRaises(AgentError):
            self.tools.apply_edits([{**self.local(old="2", new="3"), "expected_sha256": before["sha256"]}])
        with self.assertRaises(AgentError):
            self.tools.apply_edits([self.local(old="2", new="3")])
        after = self.tools.read_file("a.py")
        self.assertEqual(after["content"], "value = 2\n")
        self.assertNotEqual(after["sha256"], before["sha256"])
        self.tools.apply_edits([self.local(old="2", new="3")])

    def test_crlf_bytes_are_preserved_and_mixed_endings_rejected(self):
        (self.repo / "a.py").write_bytes(b"value = 1\r\nnext_value = 4\r\n")
        self.tools.read_file("a.py")
        with self.assertRaises(AgentError):
            self.tools.apply_edits([self.local(old="value = 1\r\n", new="value = 2\n")])
        self.tools.apply_edits([self.local()])
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 2\r\nnext_value = 4\r\n")

    def test_existing_file_mode_is_preserved(self):
        target = self.repo / "a.py"
        target.chmod(0o755)
        mode = stat.S_IMODE(target.stat().st_mode)
        self.tools.apply_edits([self.replace()])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), mode)

    def test_creation_requires_absence_reason_and_supported_text_type(self):
        create = {"kind": "create", "path": "src/new.c", "content": "int fixed = 1;\n",
                  "reason": "Provide missing compatibility helper"}
        self.tools.apply_edits([create])
        self.assertEqual((self.repo / "src/new.c").read_bytes(), b"int fixed = 1;\n")
        for bad in [create, {**create, "path": "bad.bin"}, {**create, "path": "task.json"},
                    {**create, "path": "bad.c", "reason": ""},
                    {**create, "path": "bad.c", "content": "binary\0"}]:
            with self.subTest(edit=bad), self.assertRaises(AgentError):
                self.tools.apply_edits([bad])

    @unittest.skipIf(os.name == "nt", "POSIX executable modes require Linux; covered in WSL")
    def test_created_executable_mode_survives_replay(self):
        self.tools.apply_edits([{"kind": "create", "path": "compat.sh", "content": "echo compatible\n",
                                 "reason": "Missing build helper", "executable": True}])
        self.assertEqual(stat.S_IMODE((self.repo / "compat.sh").stat().st_mode), 0o755)
        dest = self.root / "replay"
        self.tools.replay(dest)
        self.assertEqual(stat.S_IMODE((dest / "compat.sh").stat().st_mode), 0o755)

    def test_all_participants_validated_before_any_publish(self):
        good = self.replace()
        with self.assertRaises(AgentError):
            self.tools.apply_edits([good, self.local("b.c", "1", "2")])
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 1\n")

    def test_failed_second_publish_restores_bytes_modes_and_creation(self):
        edits = [self.replace(), {"kind": "create", "path": "new.c", "content": "int y;\n", "reason": "Helper"},
                 self.replace("b.c", "int x = 2;\n")]
        mode = stat.S_IMODE((self.repo / "a.py").stat().st_mode)
        real_replace = os.replace
        def failing(source, path):
            if path == self.repo / "b.c" and Path(source).read_bytes() == b"int x = 2;\n":
                raise OSError("Synthetic disk error")
            real_replace(source, path)
        with patch("src.source_tools.os.replace", side_effect=failing):
            with self.assertRaises(OSError):
                self.tools.apply_edits(edits)
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 1\n")
        self.assertFalse((self.repo / "new.c").exists())
        self.assertEqual(stat.S_IMODE((self.repo / "a.py").stat().st_mode), mode)
        self.assertEqual(self.tools.candidate()["modified_paths"], [])

    def test_cancellation_rolls_back_transaction(self):
        edits = [self.replace(), self.replace("b.c", "int x = 2;\n")]
        real_replace = os.replace
        def cancelled(source, path):
            if path == self.repo / "b.c" and Path(source).read_bytes() == b"int x = 2;\n":
                raise KeyboardInterrupt()
            real_replace(source, path)
        with patch("src.source_tools.os.replace", side_effect=cancelled):
            with self.assertRaises(KeyboardInterrupt):
                self.tools.apply_edits(edits)
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 1\n")

    def crash_publish(self, before_replace=False):
        code = """
import os, sys
from pathlib import Path
from src.source_tools import SourceTools
from src.common import atomic_write
import src.source_tools as module
repo, output = map(Path, sys.argv[1:])
tools = SourceTools(repo, output)
edits = []
for path, content in [('a.py', 'value = 2\\n'), ('b.c', 'int x = 2;\\n')]:
    page = tools.read_file(path)
    edits.append(dict(kind='replace', path=path, reason='Compatibility', expected_sha256=page['sha256'], content=content))
original_replace = os.replace
def crash(source, target):
    if target == repo / 'a.py' and os.environ.get('BB_TEST_DIE_BEFORE_REPLACE') == '1':
        os._exit(19)
    original_replace(source, target)
    if target == repo / 'a.py':
        os._exit(19)
os.replace = crash
tools.apply_edits(edits)
"""
        environment = {**os.environ, "BB_TEST_DIE_BEFORE_REPLACE": "1" if before_replace else "0"}
        result = subprocess.run([sys.executable, "-c", code, str(self.repo), str(self.output)],
                                cwd=Path(__file__).resolve().parents[2], capture_output=True, env=environment)
        self.assertEqual(result.returncode, 19, result.stderr.decode(errors="replace"))

    def test_process_death_inside_write_removes_only_journaled_temporary(self):
        self.crash_publish(before_replace=True)
        restarted = SourceTools(self.repo, self.output)
        restarted.recover()
        self.assertEqual(sorted(path.name for path in self.repo.iterdir()), ["a.py", "b.c"])
        self.assertEqual(restarted.candidate()["modified_paths"], [])

    def test_empty_file_requires_actual_read_for_replacement(self):
        path = self.repo / "empty.py"
        path.write_bytes(b"")
        edit = {"kind": "replace", "path": "empty.py", "expected_sha256": sha(b""),
                "content": "value = 1\n", "reason": "Missing module"}
        with self.assertRaises(AgentError):
            self.tools.apply_edits([edit])
        self.tools.read_file("empty.py")
        self.tools.apply_edits([edit])
        self.assertEqual(path.read_bytes(), b"value = 1\n")

    def test_recovery_interrupted_rollback_retries_safely(self):
        edits = [self.replace(), self.replace("b.c", "int x = 2;\n")]
        real_replace = os.replace
        def fail_publish_and_rollback(source, path):
            if path == self.repo / "b.c" and Path(source).read_bytes() == b"int x = 2;\n":
                raise OSError("Publish failed")
            if path == self.repo / "a.py" and Path(source).read_bytes() == b"value = 1\n":
                raise OSError("Rollback interrupted")
            real_replace(source, path)
        with patch("src.source_tools.os.replace", side_effect=fail_publish_and_rollback):
            with self.assertRaises(OSError):
                self.tools.apply_edits(edits)
        restarted = SourceTools(self.repo, self.output)
        self.assertEqual(restarted.recover()[0]["status"], "rolled_back")
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 1\n")

    def test_search_observes_only_returned_source_fragment(self):
        (self.repo / "b.c").write_bytes(("int x = 1;\n" + "// tail\n" * 400).encode())
        match = self.tools.search_text("x = 1", "b.c")["matches"][0]
        edit = {"kind": "edit", "path": "b.c", "expected_sha256": match["sha256"],
                "old_text": "x = 1", "new_text": "x = 2", "reason": "Compatibility"}
        with self.assertRaises(AgentError):
            self.tools.apply_edits([{"kind": "replace", "path": "b.c", "expected_sha256": match["sha256"],
                                    "content": "int x = 2;\n", "reason": "Compatibility"}])
        self.tools.apply_edits([edit])
        self.assertTrue((self.repo / "b.c").read_bytes().startswith(b"int x = 2;\n"))

    def test_restart_retains_original_baseline_and_requires_fresh_observation(self):
        self.tools.apply_edits([self.replace()])
        restarted = SourceTools(self.repo, self.output)
        with self.assertRaises(AgentError):
            restarted.apply_edits([self.local(old="2", new="3")])
        destination = self.root / "restart-replay"
        restarted.replay(destination)
        self.assertEqual((destination / "a.py").read_bytes(), b"value = 2\n")

    def test_process_death_journal_recovers_on_restart(self):
        self.crash_publish()
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 2\n")
        restarted = SourceTools(self.repo, self.output)
        records = restarted.recover()
        self.assertEqual(records[0]["status"], "rolled_back")
        self.assertEqual((self.repo / "a.py").read_bytes(), b"value = 1\n")
        self.assertEqual(restarted.recover(), [])
        self.assertEqual(restarted.candidate()["modified_paths"], [])

    def symlink(self, source, target):
        try:
            os.symlink(source, target)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows lacks symlink privilege (WinError 1314); covered in WSL")
            raise

    def test_recovery_refuses_changed_symlink_and_can_retry(self):
        self.crash_publish()
        outside = self.root / "outside.py"
        outside.write_bytes(b"external = 9\n")
        target = self.repo / "a.py"
        target.unlink()
        self.symlink(outside, target)
        restarted = SourceTools(self.repo, self.output)
        with self.assertRaises(AgentError):
            restarted.recover()
        self.assertEqual(outside.read_bytes(), b"external = 9\n")
        target.unlink()
        target.write_bytes(b"value = 2\n")
        self.assertEqual(restarted.recover()[0]["status"], "rolled_back")
        self.assertEqual(target.read_bytes(), b"value = 1\n")

    def test_net_reversion_has_empty_patch_and_baseline_hash(self):
        baseline = self.tools.candidate()["baseline_sha256"]
        self.tools.apply_edits([self.replace()])
        candidate = self.tools.candidate()
        self.assertEqual(candidate["verification_status"], "unverified")
        self.assertNotEqual(candidate["candidate_sha256"], baseline)
        self.assertIn("+value = 2", candidate["diff"])
        self.tools.apply_edits([self.replace(content="value = 1\n")])
        candidate = self.tools.candidate()
        self.assertEqual(candidate["modified_paths"], [])
        self.assertEqual(candidate["diff"], "")
        self.assertEqual(candidate["candidate_sha256"], baseline)

    def test_replay_uses_original_baseline_and_committed_operations(self):
        self.tools.apply_edits([self.replace()])
        self.tools.apply_edits([{"kind": "create", "path": "helper.c", "content": "int helper;\n", "reason": "Helper"}])
        destination = self.root / "replayed"
        receipt = self.tools.replay(destination)
        self.assertEqual((destination / "a.py").read_bytes(), b"value = 2\n")
        self.assertEqual((destination / "b.c").read_bytes(), b"int x = 1;\n")
        self.assertEqual((destination / "helper.c").read_bytes(), b"int helper;\n")
        self.assertEqual(receipt["candidate_sha256"], self.tools.candidate()["candidate_sha256"])
        with self.assertRaises(AgentError):
            self.tools.replay(destination)

    def test_replay_rejects_untracked_external_changes(self):
        self.tools.apply_edits([self.replace()])
        (self.repo / "b.c").write_bytes(b"int hidden = 9;\n")
        with self.assertRaises(AgentError):
            self.tools.replay(self.root / "replayed")

    def test_legitimate_test_import_compatibility_retains_assertions(self):
        path = self.repo / "test_compat.py"
        path.write_bytes(b"from old_api import answer\n\ndef test_answer():\n    assert answer() == 42\n")
        edit = self.replace("test_compat.py", "from new_api import answer\n\ndef test_answer():\n    assert answer() == 42\n")
        self.tools.apply_edits([edit])
        self.assertIn("from new_api", path.read_text())

    def test_test_assertion_removal_weakening_and_coverage_bypass_rejected(self):
        path = self.repo / "tests/test_compat.py"
        path.parent.mkdir()
        original = "def test_answer():\n    assert answer() == 42\n"
        path.write_bytes(original.encode())
        for content in ["def test_answer():\n    pass\n", "def test_answer():\n    assert True\n",
                        "def test_answer():\n    if False:\n        assert answer() == 42\n",
                        "def test_answer():\n    return\n    assert answer() == 42\n",
                        "import pytest\n@pytest.mark.skip\ndef test_answer():\n    assert answer() == 42\n"]:
            with self.subTest(content=content), self.assertRaises(AgentError):
                self.tools.apply_edits([self.replace("tests/test_compat.py", content)])
        self.assertEqual(path.read_bytes(), original.encode())

    def test_test_module_discovery_cannot_be_disabled(self):
        path = self.repo / "test_enabled.py"
        original = "def test_value():\n    assert value() == 2\n"
        path.write_bytes(original.encode())
        with self.assertRaises(AgentError):
            self.tools.apply_edits([self.replace("test_enabled.py", "__test__ = False\n" + original)])
        self.assertEqual(path.read_bytes(), original.encode())

    def test_c_test_assertions_cannot_be_disabled_or_unreachable(self):
        path = self.repo / "test_enabled.c"
        original = "int main(void) {\n    ASSERT_TRUE(value() == 2);\n    return 0;\n}\n"
        path.write_bytes(original.encode())
        for new in ["#if 0\n" + original + "#endif\n", original.replace("    ASSERT_TRUE", "    return 0;\n    ASSERT_TRUE"),
                    original.replace("    ASSERT_TRUE", "    if (0) ASSERT_TRUE")]:
            with self.subTest(content=new), self.assertRaises(AgentError):
                self.tools.apply_edits([self.replace("test_enabled.c", new)])
        self.assertEqual(path.read_bytes(), original.encode())

    def test_path_escape_metadata_hardlink_and_symlink_rejected(self):
        for path in ["../escape.c", "a//b.c", "a\\b.c", "case.json", ".env", "dir/../a.py", "task.json "]:
            with self.subTest(path=path), self.assertRaises(AgentError):
                self.tools.apply_edits([{"kind": "create", "path": path, "content": "int x;\n", "reason": "Helper"}])
        os.link(self.repo / "a.py", self.repo / "hard.py")
        with self.assertRaises(AgentError):
            self.tools.read_file("hard.py")
        (self.repo / "hard.py").unlink()
    def test_symlink_read_is_rejected(self):
        self.symlink(self.root / "outside.py", self.repo / "link.py")
        with self.assertRaises(AgentError):
            self.tools.read_file("link.py")

    @unittest.skipUnless(os.name == "nt", "Windows junction behavior; symlink equivalent covered on Linux")
    def test_windows_junction_read_and_creation_are_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret.c").write_bytes(b"int untouched = 1;\n")
        junction = self.repo / "junction"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.addCleanup(os.rmdir, junction)
        with self.assertRaises(AgentError):
            self.tools.read_file("junction/secret.c")
        with self.assertRaises(AgentError):
            self.tools.apply_edits([{"kind": "create", "path": "junction/created.c", "content": "int x;\n", "reason": "Helper"}])
        self.assertEqual((outside / "secret.c").read_bytes(), b"int untouched = 1;\n")
        self.assertFalse((outside / "created.c").exists())

    def test_list_search_and_large_reasonable_transaction(self):
        paths = ["a.py", "b.c", "c.c", "d.c"]
        for path in paths[2:]:
            (self.repo / path).write_bytes(b"int x = 1;\n")
        listing = self.tools.list_files(offset=1, limit=2)
        self.assertEqual([entry["path"] for entry in listing["files"]], ["b.c", "c.c"])
        matches = self.tools.search_text("int", "*.c")["matches"]
        self.assertEqual(len(matches), 3)
        edits = [self.replace(path, "value = 2\n" if path.endswith(".py") else "int x = 2;\n" * 200) for path in paths]
        self.tools.apply_edits(edits)
        self.assertEqual(self.tools.candidate()["modified_paths"], paths)

    def test_invalid_page_and_action_types_rejected(self):
        for offset, limit in [(True, 1), (-1, 1), (100, 1), (0, 0), (0, True)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(AgentError):
                self.tools.read_file("a.py", offset, limit)
        for edit in [{**self.replace(), "extra": "ignored"}, {**self.replace(), "reason": None},
                     {"kind": "create", "path": "helper.c", "reason": "Helper", "content": "int x;", "executable": 1}]:
            with self.subTest(edit=edit), self.assertRaises(AgentError):
                self.tools.apply_edits([edit])


class CompatibilityPolicyTests(unittest.TestCase):
    def test_test_source_is_an_allowed_edit_target(self):
        editable("input/tests/test_compat.py", "input")


class BuildRulePolicyTests(unittest.TestCase):
    def test_noop_debian_test_override_is_rejected_but_real_override_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'repo/debian').mkdir(parents=True)
            path=root/'repo/debian/rules'
            original='#!/usr/bin/make -f\n%:\n\tdh $@\n'
            path.write_bytes(original.encode())
            tools=SourceTools(root/'repo',root/'output')
            version=tools.read_file('debian/rules')['sha256']
            for body in ['\t:\n','\ttrue\n','\t@echo skipped\n','\t# tests handled elsewhere\n',
                         '\tpytest --collect-only\n','\tpytest --co\n','\tctest -N\n','\tctest --show-only\n',
                         '\tpytest --help\n','\tpytest --version\n','\tdh_auto_test --no-act\n']:
                path.write_bytes(original.encode())
                version=tools.read_file('debian/rules')['sha256']
                with self.subTest(body=body),self.assertRaises(AgentError):
                    tools.apply_edits([{'kind':'replace','path':'debian/rules','reason':'Compatibility','expected_sha256':version,
                                        'content':original+'\noverride_dh_auto_test:\n'+body}])
            self.assertEqual(path.read_bytes(),original.encode())
            tools.apply_edits([{'kind':'replace','path':'debian/rules','reason':'Supported test invocation','expected_sha256':version,
                                'content':original+'\noverride_dh_auto_test:\n\tdh_auto_test -- --verbose\n'}])
            self.assertIn(b'dh_auto_test -- --verbose',path.read_bytes())


if __name__ == "__main__":
    unittest.main()
