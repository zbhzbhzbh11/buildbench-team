import importlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def preflight():
    try:
        return importlib.import_module("tools.dataset.preflight")
    except ImportError as exc:
        raise AssertionError("RPM dataset preflight module is missing") from exc


class DatasetPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def package(self, name="failed_demo", spec=None):
        package = self.root / name
        package.mkdir()
        if spec is not None:
            (package / "demo.spec").write_text(spec, encoding="utf-8")
        return package

    def test_complete_source_and_patch_are_ready(self):
        package = self.package(spec="Name: demo\nVersion: 1.2\nSource0: https://example.org/demo-%{version}.tar.gz\nPatch0: fix.patch\n")
        (package / "demo-1.2.tar.gz").write_bytes(b"source")
        (package / "fix.patch").write_bytes(b"patch")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["name"], package.name)
        self.assertEqual(result["spec_path"], "demo.spec")
        self.assertEqual(set(result["source_files"]), {"demo-1.2.tar.gz", "fix.patch"})
        self.assertEqual(len(result["input_sha256"]), 64)

    def test_missing_spec_is_separate_from_missing_source(self):
        package = self.package()

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "missing_spec")

    def test_missing_service_generated_source_needs_materialization(self):
        package = self.package(spec="Name: demo\nVersion: 2\nSource0: demo-%version.tar.xz\n")
        (package / "_service").write_text("<services/>", encoding="utf-8")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "needs_materialization")
        self.assertIn("demo-2.tar.xz", result["reason"])

    def test_url_fragment_rename_is_checked_as_actual_source_name(self):
        package = self.package(spec="Name: demo\nVersion: 1\nSource0: https://example.org/v1.tar.gz#/demo-1.tar.gz\n")
        (package / "demo-1.tar.gz").write_bytes(b"source")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["source_files"], ["demo-1.tar.gz"])

    def test_url_field_macro_resolves_to_local_source_filename(self):
        package = self.package(spec="Name: demo\nVersion: 1\nURL: https://example.org/demo\nSource0: %{url}/archive/v%{version}/demo-%{version}.tar.gz\n")
        (package / "demo-1.tar.gz").write_bytes(b"source")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "ready")

    def test_unresolved_macro_does_not_claim_ready(self):
        package = self.package(spec="Name: demo\nSource0: %{unknown_name}.tar.gz\n")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "needs_materialization")

    def test_snapshot_copies_without_modifying_original(self):
        package = self.package(spec="Name: demo\nSource0: demo.tar.gz\n")
        (package / "demo.tar.gz").write_bytes(b"original")
        output = self.root / "runs" / "one"

        snapshot = preflight().snapshot_package(package, output)
        (snapshot / "demo.tar.gz").write_bytes(b"modified")

        self.assertEqual((package / "demo.tar.gz").read_bytes(), b"original")
        self.assertEqual((snapshot / "demo.tar.gz").read_bytes(), b"modified")

    def test_symlink_escape_is_rejected(self):
        package = self.package(spec="Name: demo\nSource0: demo.tar.gz\n")
        outside = self.root / "outside.tar.gz"
        outside.write_bytes(b"outside")
        try:
            (package / "demo.tar.gz").symlink_to(outside)
        except OSError:
            self.skipTest("creating symlinks requires privileges on this host")

        result = preflight().inspect_package(package)

        self.assertEqual(result["status"], "invalid_input")
        with self.assertRaises(ValueError):
            preflight().snapshot_package(package, self.root / "runs" / "one")

    def test_cli_runs_directly_from_repository_root(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "preflight_dataset.py"

        result = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True)

        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
