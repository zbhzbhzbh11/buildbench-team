import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


try:
    from tools.validation.baseline import check_local_environment, compare_baseline, check_original_failure
except ImportError:
    def check_local_environment(*args, **kwargs):
        raise AssertionError("local environment gate is missing")

    def compare_baseline(*args, **kwargs):
        raise AssertionError("baseline comparison is missing")


class BaselineGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.obs = self.root / "obs.log"
        self.local = self.root / "local.log"
        self.obs.write_text(
            "[ 166s] E AttributeError: assertEquals\n"
            "[ 166s] error: Bad exit status from /var/tmp/rpm-tmp.a (%check)\n",
            encoding="utf-8",
        )

    def result(self, status="failed"):
        return {"status": status, "log_path": str(self.local), "reason": "test"}

    def test_matching_stage_and_error_signature_is_comparable(self):
        self.local.write_text(
            "E AttributeError: assertEquals\n"
            "error: Bad exit status from /var/tmp/rpm-tmp.b (%check)\n",
            encoding="utf-8",
        )

        verdict = compare_baseline(self.obs, self.result())

        self.assertEqual(verdict["status"], "match")
        self.assertEqual(verdict["obs_stage"], "%check")
        self.assertEqual(verdict["local_stage"], "%check")

    def test_prep_failure_does_not_match_check_failure(self):
        self.local.write_text(
            "tar: Cannot open: Function not implemented\n"
            "error: Bad exit status from /var/tmp/rpm-tmp.b (%prep)\n",
            encoding="utf-8",
        )

        verdict = compare_baseline(self.obs, self.result())

        self.assertEqual(verdict["status"], "mismatch")
        self.assertEqual(verdict["local_stage"], "%prep")

    def test_environment_error_never_enters_repair(self):
        verdict = compare_baseline(self.obs, self.result("environment_error"))

        self.assertEqual(verdict["status"], "environment_error")

    def test_successful_obs_metadata_cannot_be_an_original_failure(self):
        import json
        (self.root / "obs_meta_original.json").write_text(
            json.dumps({"@attributes": {"code": "succeeded"}}), encoding="utf-8")
        self.local.write_text(self.obs.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(check_original_failure(self.obs)["status"], "not_failed")
        verdict = compare_baseline(self.obs, self.result())
        self.assertEqual(verdict["status"], "mismatch")
        self.assertIn("succeeded", verdict["reason"])

    def test_successful_obs_log_without_metadata_is_rejected(self):
        self.obs.write_text('finished "build demo.spec"\n... saving built packages\n', encoding="utf-8")
        self.assertEqual(check_original_failure(self.obs)["status"], "not_failed")

    def test_same_stage_but_different_root_error_is_mismatch(self):
        self.local.write_text(
            "fatal error: missing-header.h\n"
            "error: Bad exit status from /var/tmp/rpm-tmp.b (%check)\n",
            encoding="utf-8",
        )

        verdict = compare_baseline(self.obs, self.result())

        self.assertEqual(verdict["status"], "mismatch")

    def test_generic_shared_error_line_does_not_match_different_failures(self):
        self.obs.write_text("AttributeError: missing_method\nerror: command failed with exit status 1\n"
                            "error: Bad exit status from /var/tmp/rpm-tmp.a (%check)\n", encoding="utf-8")
        self.local.write_text("AttributeError: different_method\nerror: command failed with exit status 1\n"
                              "error: Bad exit status from /var/tmp/rpm-tmp.b (%check)\n", encoding="utf-8")
        verdict = compare_baseline(self.obs, self.result())
        self.assertEqual(verdict["status"], "mismatch")

    def test_execute_command_wrapper_does_not_match_different_failures(self):
        self.obs.write_text("AttributeError: missing_method\nerror: failed to execute command\n"
                            "error: Bad exit status from /var/tmp/rpm-tmp.a (%check)\n", encoding="utf-8")
        self.local.write_text("AttributeError: different_method\nerror: failed to execute command\n"
                              "error: Bad exit status from /var/tmp/rpm-tmp.b (%check)\n", encoding="utf-8")
        self.assertEqual(compare_baseline(self.obs, self.result())["status"], "mismatch")

    def test_environment_gate_detects_qemu_nested_tar_failure(self):
        config = {"docker": {"image": "riscv-image:fixed", "platform": "linux/riscv64",
                             "profile": "smoke", "install_buildrequires": False,
                             "rpmbuild_nodeps": True}}
        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["docker", "info"]:
                return subprocess.CompletedProcess(cmd, 0, "27.3.1\n")
            if cmd[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(cmd, 0, "sha256:fixed\n")
            self.assertIn("sha256:fixed", cmd)
            return subprocess.CompletedProcess(cmd, 1, "tar: sub/a: Cannot open: Function not implemented")
        with patch("tools.validation.baseline.subprocess.run", side_effect=fake_run):
            verdict = check_local_environment(config)

        self.assertEqual(verdict["status"], "environment_error")
        self.assertIn("tar", verdict["reason"].lower())

    def test_environment_gate_requires_dependency_config_for_strict_profile(self):
        config = {"docker": {"image": "riscv-image:fixed", "platform": "linux/riscv64",
                             "profile": "strict-docker", "install_buildrequires": False,
                             "rpmbuild_nodeps": True}}
        with patch("tools.validation.baseline.subprocess.run") as run:
            verdict = check_local_environment(config)

        self.assertEqual(verdict["status"], "environment_error")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
