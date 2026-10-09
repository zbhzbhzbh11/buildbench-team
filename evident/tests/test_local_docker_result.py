import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.validation.local_result import checked_artifacts
from tools.validation import check_build_res


try:
    from tools.validation.docker_build import run_docker_build_result, _container_script
except ImportError:
    def run_docker_build_result(*args, **kwargs):
        raise AssertionError("structured Docker result API is missing")


class LocalDockerResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = self.root / "package"
        self.package.mkdir()
        (self.package / "demo.spec").write_text("Name: demo\nVersion: 1\nSource0: demo.tar.gz\n", encoding="utf-8")
        (self.package / "demo.tar.gz").write_bytes(b"source")
        self.config = {
            "target": {"architecture": "riscv64"},
            "docker": {
                "image": "local-riscv-image:fixed",
                "platform": "linux/riscv64",
                "profile": "smoke",
                "install_buildrequires": False,
                "rpmbuild_nodeps": True,
                "timeout_seconds": 30,
            },
        }

    def _fake_docker(self, output, *, exit_code=0, arch="riscv64", artifacts=True, log="build output\n"):
        def run(cmd, **kwargs):
            if cmd[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(cmd, 0, "sha256:fixed-image\n")
            self.assertEqual(cmd[:3], ["docker", "run", "--rm"])
            self.assertIn("--pull", cmd)
            self.assertEqual(cmd[cmd.index("--pull") + 1], "never")
            self.assertIn("--platform", cmd)
            self.assertEqual(cmd[cmd.index("--platform") + 1], "linux/riscv64")
            self.assertIn(f"{self.package.resolve()}:/workspace:ro", cmd)
            self.assertIn("sha256:fixed-image", cmd)
            if artifacts:
                rpm = output / "artifacts" / "RPMS" / arch / "demo-1-1.rpm"
                rpm.parent.mkdir(parents=True)
                rpm.write_bytes(b"rpm binary")
                srpm = output / "artifacts" / "SRPMS" / "demo-1-1.src.rpm"
                srpm.parent.mkdir(parents=True)
                srpm.write_bytes(b"rpm source")
                (output / "artifacts.tsv").write_text(
                    f"RPMS/{arch}/demo-1-1.rpm\tdemo\t{arch}\t(none)\n"
                    "SRPMS/demo-1-1.src.rpm\tdemo\tnoarch\t1\n",
                    encoding="utf-8",
                )
            kwargs["stdout"].write(log.encode("utf-8"))
            return subprocess.CompletedProcess(cmd, exit_code)
        return run

    def test_success_requires_checked_binary_and_source_rpms(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=self._fake_docker(output)):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["artifacts_checked"])
        self.assertEqual(len(result["artifacts"]), 2)
        self.assertEqual(result["image_id"], "sha256:fixed-image")
        self.assertEqual(result["platform"], "linux/riscv64")
        self.assertEqual(result["validation_profile"], "smoke")
        self.assertEqual((output / "build.log").read_text(), "build output\n")
        self.assertEqual(len(result["log_sha256"]), 64)
        self.assertEqual(len(result["source_sha256"]), 64)

    def test_srpm_is_identified_by_rpm_sourcepackage_tag_not_arch(self):
        output = self.root / "build"
        binary = output / "artifacts" / "RPMS" / "noarch" / "demo.noarch.rpm"
        source = output / "artifacts" / "SRPMS" / "demo.src.rpm"
        binary.parent.mkdir(parents=True)
        source.parent.mkdir(parents=True)
        binary.write_bytes(b"binary")
        source.write_bytes(b"source")
        (output / "artifacts.tsv").write_text(
            "RPMS/noarch/demo.noarch.rpm\tdemo\tnoarch\t(none)\n"
            "SRPMS/demo.src.rpm\tdemo\tnoarch\t1\n",
            encoding="utf-8",
        )

        artifacts, issue = checked_artifacts(output, "riscv64")

        self.assertIsNone(issue)
        self.assertEqual(len(artifacts), 2)

    def test_zero_exit_without_artifacts_is_failure(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=self._fake_docker(output, artifacts=False)):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["artifacts_checked"])

    def test_wrong_architecture_is_failure(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=self._fake_docker(output, arch="x86_64")):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "failed")

    def test_nonzero_build_exit_is_failure_even_with_artifacts(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=self._fake_docker(output, exit_code=1)):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 1)

    def test_non_utf8_docker_output_is_preserved_byte_for_byte(self):
        output = self.root / "build"
        raw = b"Executing(%build)\ncompiler output: \xff\nerror: compilation failed\n"
        real_run = subprocess.run

        def run(cmd, **kwargs):
            if cmd[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(cmd, 0, "sha256:fixed-image\n")
            return real_run(
                [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({raw!r}); sys.exit(1)"],
                **kwargs,
            )

        with patch("tools.validation.docker_build.subprocess.run", side_effect=run):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "failed")
        self.assertEqual((output / "build.log").read_bytes(), raw)
        self.assertEqual(result["log_sha256"], hashlib.sha256(raw).hexdigest())

    def test_nonzero_exit_without_output_is_environment_error(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run",
                   side_effect=self._fake_docker(output, exit_code=1, artifacts=False, log="")):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "environment_error")
        self.assertIn("no output", result["reason"].lower())

    def test_qemu_tar_syscall_failure_is_environment_error(self):
        output = self.root / "build"
        log = "/usr/bin/tar: sub/a: Cannot open: Function not implemented\n"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=self._fake_docker(output, exit_code=1, artifacts=False, log=log)):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "environment_error")

    def test_bootstrap_solver_failure_is_environment_error(self):
        script = _container_script("demo.spec", None, "linux/riscv64", False,
                                   True, True, False, [])
        self.assertIn("Build dependency bootstrap failed", script)
        output = self.root / "build"
        log = "Solver canceled by user request\nBuild dependency bootstrap failed.\n"
        with patch("tools.validation.baseline.check_local_environment",
                   return_value={"status": "ready", "image_id": "sha256:fixed-image"}), \
             patch("tools.validation.docker_build.subprocess.run",
                   side_effect=self._fake_docker(output, exit_code=88, artifacts=False, log=log)):
            result = run_docker_build_result(self.package, "demo",
                                              {**self.config, "docker": {**self.config["docker"],
                                               "profile": "strict-docker", "install_buildrequires": True,
                                               "rpmbuild_nodeps": False}}, output)
        self.assertEqual(result["status"], "environment_error")

    def test_repository_refresh_failure_is_environment_error_not_package_failure(self):
        output = self.root / "build"
        log = ("Repository 'openSUSE-Tumbleweed-Oss' is invalid.\n"
               "Failed to retrieve new repository metadata.\n"
               "Could not refresh the repositories because of errors.\n")
        with patch("tools.validation.docker_build.subprocess.run",
                   side_effect=self._fake_docker(output, exit_code=4, artifacts=False, log=log)):
            result = run_docker_build_result(self.package, "demo", self.config, output)
        self.assertEqual(result["status"], "environment_error")
        self.assertEqual((output / "build.log").read_bytes(), log.encode("utf-8"))
        self.assertEqual(result["log_sha256"], hashlib.sha256(log.encode("utf-8")).hexdigest())

    def test_container_normalizes_crlf_spec_without_editing_input(self):
        script = _container_script("demo.spec", None, "linux/riscv64", False,
                                   True, True, False, [])
        self.assertIn("sed 's/\\r$//' demo.spec > /tmp/evident-normalized.spec", script)
        self.assertIn("rpmspec -q --buildrequires /tmp/evident-normalized.spec", script)
        self.assertIn("cp -a /tmp/evident-normalized.spec /tmp/rpmbuild/SPECS/demo.spec", script)

    def test_missing_docker_is_environment_error(self):
        output = self.root / "build"
        with patch("tools.validation.docker_build.subprocess.run", side_effect=FileNotFoundError("docker")):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "environment_error")

    @unittest.skipUnless(__import__('os').name == 'nt', 'Windows extended filesystem paths')
    def test_extended_windows_paths_are_not_forwarded_as_docker_volume_syntax(self):
        package = Path('\\\\?\\' + str(self.package.resolve()))
        output = Path('\\\\?\\' + str((self.root / 'extended-output').resolve()))
        mounts = []
        def run(cmd, **kwargs):
            if cmd[:3] == ['docker', 'image', 'inspect']:
                return subprocess.CompletedProcess(cmd, 0, 'sha256:fixed-image\n')
            mounts.extend(cmd[i + 1] for i, arg in enumerate(cmd) if arg == '-v')
            kwargs['stdout'].write(b'package build failed\n')
            return subprocess.CompletedProcess(cmd, 1)
        with patch('tools.validation.docker_build.subprocess.run', side_effect=run):
            result = run_docker_build_result(package, 'demo', self.config, output)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(mounts, [str(self.package.resolve()) + ':/workspace:ro', str(self.root / 'extended-output') + ':/output:rw'])

    def test_timeout_preserves_partial_log(self):
        output = self.root / "build"
        def timed_out(cmd, **kwargs):
            if cmd[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(cmd, 0, "sha256:fixed-image\n")
            kwargs["stdout"].write(b"partial log")
            raise subprocess.TimeoutExpired(cmd, timeout=30)
        with patch("tools.validation.docker_build.subprocess.run", side_effect=timed_out):
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "timeout")
        self.assertIn("partial log", (output / "build.log").read_text())

    def test_timeout_removes_only_its_owned_container_and_preserves_raw_log(self):
        import json
        output = self.root / 'owned-timeout'
        removed = []
        run_id = None
        name = None
        def run(cmd, **kwargs):
            nonlocal run_id, name
            if cmd[:3] == ['docker', 'image', 'inspect']:
                return subprocess.CompletedProcess(cmd, 0, 'sha256:fixed-image\n')
            if cmd[:2] == ['docker', 'run']:
                name = cmd[cmd.index('--name') + 1]
                run_id = cmd[cmd.index('--label') + 1].split('=', 1)[1]
                kwargs['stdout'].write(b'partial\xff\xfe\n')
                raise subprocess.TimeoutExpired(cmd, 30)
            if cmd[:3] == ['docker', 'container', 'inspect']:
                self.assertEqual(cmd[-1], name)
                return subprocess.CompletedProcess(cmd, 0, json.dumps([{'Id': 'a' * 64, 'Name': '/' + name, 'Config': {'Labels': {'evident.run_id': run_id}}}]))
            if cmd[:3] == ['docker', 'rm', '-f']:
                removed.append(cmd[-1])
                return subprocess.CompletedProcess(cmd, 0, '')
            raise AssertionError(cmd)
        with patch('tools.validation.docker_build.subprocess.run', side_effect=run):
            result = run_docker_build_result(self.package, 'demo', self.config, output)
        self.assertEqual(result['status'], 'timeout')
        self.assertEqual(removed, ['a' * 64])
        self.assertEqual(result['container_cleanup']['status'], 'removed')
        self.assertEqual((output / 'build.log').read_bytes(), b'partial\xff\xfe\n')

    def test_timeout_refuses_container_with_another_owner(self):
        import json
        output = self.root / 'other-owner'
        def run(cmd, **kwargs):
            if cmd[:3] == ['docker', 'image', 'inspect']:
                return subprocess.CompletedProcess(cmd, 0, 'sha256:fixed-image\n')
            if cmd[:2] == ['docker', 'run']:
                kwargs['stdout'].write(b'partial')
                raise subprocess.TimeoutExpired(cmd, 30)
            if cmd[:3] == ['docker', 'container', 'inspect']:
                return subprocess.CompletedProcess(cmd, 0, json.dumps([{'Id': 'b' * 64, 'Name': '/' + cmd[-1], 'Config': {'Labels': {'evident.run_id': 'another-run'}}}]))
            raise AssertionError('Unowned container must not be removed')
        with patch('tools.validation.docker_build.subprocess.run', side_effect=run):
            result = run_docker_build_result(self.package, 'demo', self.config, output)
        self.assertEqual(result['container_cleanup']['status'], 'ownership_mismatch')

    def test_strict_profile_rejects_nodeps_before_running(self):
        output = self.root / "build"
        self.config["docker"]["profile"] = "strict-docker"
        with patch("tools.validation.docker_build.subprocess.run") as run:
            result = run_docker_build_result(self.package, "demo", self.config, output)

        self.assertEqual(result["status"], "environment_error")
        run.assert_not_called()

    def test_strict_profile_rejects_non_riscv_platform(self):
        output = self.root / "build"
        self.config["docker"].update(profile="strict-docker", install_buildrequires=True,
                                     rpmbuild_nodeps=False, platform="linux/amd64")
        with patch("tools.validation.docker_build.subprocess.run") as run:
            result = run_docker_build_result(self.package, "demo", self.config, output)
        self.assertEqual(result["status"], "environment_error")
        self.assertIn("riscv64", result["reason"])
        run.assert_not_called()

    def test_strict_direct_validator_runs_environment_gate(self):
        output = self.root / "build"
        self.config["docker"].update(profile="strict-docker", install_buildrequires=True,
                                     rpmbuild_nodeps=False)
        with patch("tools.validation.baseline.check_local_environment",
                   return_value={"status": "environment_error", "reason": "QEMU tar ENOSYS"}), \
             patch("tools.validation.docker_build.subprocess.run") as run:
            result = run_docker_build_result(self.package, "demo", self.config, output)
        self.assertEqual(result["status"], "environment_error")
        self.assertIn("QEMU", result["reason"])
        run.assert_not_called()

    def test_check_main_result_routes_to_structured_docker_backend(self):
        output = self.root / "build"
        expected = {"status": "failed", "reason": "build failed"}
        with patch.object(check_build_res, "load_config", return_value=self.config), \
             patch.object(check_build_res, "run_docker_build_result", return_value=expected, create=True) as build:
            actual = getattr(check_build_res, "check_main_result", lambda *_: None)(self.package, "demo", output)

        self.assertEqual(actual, expected)
        build.assert_called_once_with(self.package, "demo", self.config, output)


if __name__ == "__main__":
    unittest.main()
