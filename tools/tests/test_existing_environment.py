from __future__ import annotations

import json
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.iteration_controller import matching_failure, signature
from tools.prepare_existing_case import cached_image, prepare_existing
from tools.build_backend import DockerDebianBackend
from src.log_analyzer import analyze
from tools.finalize_pending_verification import OLD, NEW, only_artifact_tmpfs_change
from src.common import AgentError, digest, write_json


class FailureMatchingTests(unittest.TestCase):
    def test_build_root_only_changes_do_not_change_failure(self):
        message = "help2man: can't get `--help' info from "
        official = message + "/<<BUILDDIR>>/example-1.2/debian/wrappers/tool"
        for root in ("/build/source", "/work/source", "/<<PKGBUILDDIR>>"):
            self.assertEqual(signature(official), signature(message + root + "/debian/wrappers/tool"))

    def test_relative_filename_and_diagnostic_remain_significant(self):
        self.assertNotEqual(signature("fatal error: /build/source/include/one.h missing"),
                            signature("fatal error: /work/source/include/two.h missing"))
        self.assertNotEqual(signature("error: /build/source/tool missing"),
                            signature("error: /work/source/tool permission denied"))

    def test_generic_wrapper_cannot_mask_different_root_causes(self):
        def summary(error):
            return {"candidates": [{"text": error, "score": 95},
                    {"text": "dpkg-buildpackage: error: subprocess returned exit status 2", "score": 15}]}
        self.assertFalse(matching_failure(summary("fatal error: first.h missing"), summary("fatal error: other.h missing")))
        self.assertTrue(matching_failure(summary("fatal error: first.h missing"), summary("fatal error: first.h missing")))

    def test_empty_summary_does_not_match(self):
        self.assertFalse(matching_failure({"candidates": []}, {"candidates": []}))


class ExistingPreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.case, self.inputs, self.report = root / "case", root / "inputs", root / "report.json"
        (self.case / "source/input").mkdir(parents=True)
        (self.case / "logs").mkdir()
        (self.case / "checksums").mkdir()
        (self.case / "logs/target-failure.log").write_text("error: synthetic\n")
        write_json(self.case / "case.json", {"case_id": "synthetic", "platform": {
            "target_arch": "amd64", "distribution": "ubuntu", "series": "focal"}})
        (self.case / "source/input/example.dsc").write_bytes(b"synthetic archive descriptor")
        write_json(self.case / "checksums/source-input.sha256.json", {"case_id": "synthetic", "files": [
            {"path": "example.dsc", "sha256": digest(b"synthetic archive descriptor"), "bytes": 28}]})
        write_json(self.report, {"manifest": {"case_id": "synthetic", "integrity": "verified"},
                                "builder_image": {"image_id": "sha256:" + "a" * 64}})

    def test_case_identity_mismatch_prevents_any_docker_call(self):
        write_json(self.report, {"manifest": {"case_id": "different"}})
        with patch("tools.prepare_existing_case.subprocess.check_output") as command:
            with self.assertRaisesRegex(AgentError, "does not belong"):
                prepare_existing(self.case, self.report, self.inputs)
            command.assert_not_called()

    def test_bad_archive_checksum_prevents_any_docker_call(self):
        (self.case / "source/input/example.dsc").write_bytes(b"modified")
        with patch("tools.prepare_existing_case.subprocess.check_output") as command:
            with self.assertRaisesRegex(AgentError, "checksum mismatch"):
                prepare_existing(self.case, self.report, self.inputs)
            command.assert_not_called()

    def test_existing_destination_is_not_overwritten(self):
        self.inputs.mkdir()
        with self.assertRaisesRegex(AgentError, "must be new"):
            prepare_existing(self.case, self.report, self.inputs)

    def test_cached_image_identity_and_architecture(self):
        value = [{"Id": "sha256:" + "b" * 64, "Os": "linux", "Architecture": "amd64"}]
        with patch("tools.prepare_existing_case.subprocess.check_output", return_value=json.dumps(value).encode()) as command:
            self.assertEqual(cached_image("existing-tag"), value[0]["Id"])
            self.assertEqual(command.call_args.args[0], ["docker", "image", "inspect", "existing-tag"])
        value[0]["Architecture"] = "arm64"
        with patch("tools.prepare_existing_case.subprocess.check_output", return_value=json.dumps(value).encode()):
            with self.assertRaisesRegex(AgentError, "amd64"):
                cached_image("existing-tag")


class LiveBackendRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        profile = self.root / "profile.json"
        write_json(profile, {"schema_version": "docker-debian.1", "backend_id": "synthetic",
            "image": "sha256:" + "a" * 64, "target_arch": "amd64", "distribution": "ubuntu:focal",
            "platform": "linux/amd64", "expected_packages": ["example"]})
        self.backend = DockerDebianBackend(profile)
        self.request = {"task_id": "synthetic", "candidate_sha256": "b" * 64,
            "environment_sha256": "c" * 64, "target_arch": "amd64", "backend_id": "synthetic"}

    def test_logs_are_collected_as_a_single_ordered_stream(self):
        output = b"running tests\ndh binary --buildsystem=pybuild\nhelp2man: can't get help info\n"
        inspected = {"State": {"Status": "exited", "Running": False, "ExitCode": 2}}
        with patch.object(self.backend, "_inspect", return_value=inspected), patch(
                "tools.build_backend.subprocess.run", return_value=subprocess.CompletedProcess([], 0, output)) as command:
            result = self.backend._finish(self.request, self.root)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(command.call_args.kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual((self.root / "build.log").read_bytes(), output)
        self.assertEqual(analyze(self.root / "build.log")["candidates"][0]["stage"], "package")

    def test_missing_docker_logs_stay_pending(self):
        inspected = {"State": {"Status": "exited", "Running": False, "ExitCode": 0}}
        with patch.object(self.backend, "_inspect", return_value=inspected), patch(
                "tools.build_backend.subprocess.run", return_value=subprocess.CompletedProcess([], 1, b"log query unavailable")):
            result = self.backend._finish(self.request, self.root)
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["terminal"])
        self.assertFalse(result["log_complete"])

    def test_tests_are_explicitly_enabled_and_recorded(self):
        self.assertEqual(self.backend.environment["build_env"]["DEB_BUILD_OPTIONS"], "")
        self.assertEqual(self.backend.environment["build_env"]["DEB_BUILD_PROFILES"], "")

    def test_artifact_recovery_allows_only_tmpfs_addition(self):
        before = b"prefix " + OLD + b" suffix"
        self.assertTrue(only_artifact_tmpfs_change(before, before.replace(OLD, NEW)))
        self.assertFalse(only_artifact_tmpfs_change(before, before.replace(OLD, NEW) + b"other change"))
        self.assertFalse(only_artifact_tmpfs_change(before + OLD, (before + OLD).replace(OLD, NEW)))


if __name__ == "__main__":
    unittest.main()
