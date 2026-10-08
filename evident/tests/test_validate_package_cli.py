import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import validate_package


class ValidatePackageCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = self.root / "demo"
        self.package.mkdir()
        self.output = self.root / "build"
        self.config = {"validator": {"backend": "docker"}, "docker": {
            "image": "fixed", "profile": "smoke", "install_buildrequires": False,
            "rpmbuild_nodeps": True,
        }}

    def test_environment_gate_prevents_build(self):
        args = ["validate_package.py", str(self.package), "--profile", "smoke",
                "--output-dir", str(self.output)]
        with patch("sys.argv", args), patch.object(validate_package, "load_config", return_value=self.config), \
             patch.object(validate_package, "check_local_environment", return_value={"status": "environment_error", "reason": "tar ENOSYS"}, create=True), \
             patch.object(validate_package, "run_docker_build_result", create=True) as build, redirect_stdout(io.StringIO()):
            exit_code = validate_package.main()

        self.assertEqual(exit_code, 2)
        build.assert_not_called()

    def test_strict_profile_disables_nodeps_and_prepares_dependencies(self):
        args = ["validate_package.py", str(self.package), "--profile", "strict-docker",
                "--output-dir", str(self.output)]
        seen = {}
        def fake_build(package_dir, package_name, config, output_dir):
            seen.update(config["docker"])
            return {"status": "failed", "reason": "package failure"}
        with patch("sys.argv", args), patch.object(validate_package, "load_config", return_value=self.config), \
             patch.object(validate_package, "check_local_environment", return_value={"status": "ready"}, create=True), \
             patch.object(validate_package, "run_docker_build_result", side_effect=fake_build, create=True), \
             redirect_stdout(io.StringIO()):
            exit_code = validate_package.main()

        self.assertEqual(exit_code, 1)
        self.assertFalse(seen["rpmbuild_nodeps"])
        self.assertTrue(seen["install_buildrequires"])

    def test_osc_profile_reaches_local_backend(self):
        args = ["validate_package.py", str(self.package), "--profile", "osc-local",
                "--output-dir", str(self.output)]
        with patch("sys.argv", args), patch.object(validate_package, "load_config", return_value=self.config), \
             patch.object(validate_package, "run_osc_build_result", return_value={"status": "failed", "reason": "package failure"}) as build, \
             redirect_stdout(io.StringIO()):
            exit_code = validate_package.main()
        self.assertEqual(exit_code, 1)
        build.assert_called_once()


if __name__ == "__main__":
    unittest.main()
