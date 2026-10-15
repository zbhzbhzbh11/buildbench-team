import hashlib
import io
import json
import hashlib
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from tools.analysis_and_repair.anomaly_detection import RunAnomalyDetection


class RepairEvidenceTests(unittest.TestCase):
    def _edit(self, file_path, new_content):
        original = Path(file_path).read_bytes()
        result = json.loads(server.apply_text_edits_tool(file_path, hashlib.sha256(original).hexdigest(),
                            [{'old_text': original.decode('utf-8'), 'new_text': new_content}]))
        return result['reason'] if result['success'] else 'Error: ' + result['reason']

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / "data"
        self.package = self.base / "failed_demo"
        self.package.mkdir(parents=True)
        (self.package / "demo.spec").write_text("Name: demo\nVersion: 1\n", encoding="utf-8")
        self.work = self.root / "work"
        self.results = self.root / "results"
        self.results.mkdir()
        for state in server.server_state.values():
            state.clear()
        init = json.loads(server.init_package_environment_tool(str(self.base), "failed_demo",
                                                               str(self.work), str(self.results)))
        self.assertTrue(init["success"], init)
        self.source = Path(init["package_path"])
        self.spec = self.source / "demo.spec"

    def test_edit_outside_registered_workspace_is_rejected(self):
        outside = self.root / "outside.txt"
        outside.write_text("private", encoding="utf-8")

        response = server.modify_file_tool(str(outside), "changed")

        self.assertIn("Error", response)
        self.assertEqual(outside.read_text(encoding="utf-8"), "private")

    def test_edit_records_hashes_and_invalidates_cached_reads(self):
        original = self.spec.read_bytes()
        server.server_state["tool_cache"]["failed_demo"] = {"read::spec": "old content"}

        response = self._edit(str(self.spec), "Name: demo\nVersion: 2\n")

        self.assertIn("Success", response)
        history = server.server_state["modification_history"]["failed_demo"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["old_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(history[0]["new_sha256"], hashlib.sha256(self.spec.read_bytes()).hexdigest())
        self.assertEqual(server.server_state["tool_cache"]["failed_demo"], {})

    def test_repeat_counter_uses_recorded_call_key(self):
        key = 'get_file_content_tool::{"file_path":"demo.spec"}'
        server.record_tool_call_history(key, "failed_demo")

        response = json.loads(server.check_repeat_tool_call("get_file_content_tool", key, 1, "failed_demo"))

        self.assertFalse(response["allowed"])

    def test_explicit_latest_log_is_selected(self):
        original = self.source / "obs_log_original.txt"
        latest = self.source / "build-latest.log"
        original.write_text("old failure", encoding="utf-8")
        latest.write_text("new failure", encoding="utf-8")
        server.server_state["latest_logs"]["failed_demo"] = str(latest)
        with patch.object(server, "RunAnomalyDetection") as detector:
            detector.return_value.run_anomaly_detection.return_value = ["new failure"]
            result = server.log_anomaly_detection_tool(str(self.source), str(latest))

        self.assertEqual(result, ["new failure"])
        self.assertEqual(Path(detector.call_args.kwargs["log_path"]), latest)

    def test_old_log_is_rejected_after_new_build_log_exists(self):
        original = self.source / "obs_log_original.txt"
        original.write_text("old failure", encoding="utf-8")
        latest = self.source / "latest.log"
        latest.write_text("new failure", encoding="utf-8")
        server.server_state["latest_logs"]["failed_demo"] = str(latest)
        response = server.log_anomaly_detection_tool(str(self.source), str(original))
        self.assertIn("Error", response)
        self.assertIn("Error", server.get_file_content_tool(str(original)))

    def test_structure_tool_rejects_directory_outside_active_workspace(self):
        self.assertIn("Error", server.get_structure_of_files(str(self.package)))

    def test_symlink_outside_workspace_is_rejected(self):
        outside = self.root / "outside.txt"
        outside.write_text("private", encoding="utf-8")
        link = self.source / "link.txt"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("creating symlinks requires privileges on this host")

        response = server.modify_file_tool(str(link), "changed")

        self.assertIn("Error", response)
        self.assertEqual(outside.read_text(encoding="utf-8"), "private")

    def test_anomaly_pipeline_processes_only_selected_log(self):
        original = self.source / "original.txt"
        latest = self.source / "latest.log"
        original.write_text("old failure", encoding="utf-8")
        latest.write_text("new failure", encoding="utf-8")
        config = {"paths": {
            "structure_dir": str(self.root / "structured"),
            "parsed_templates_dir": str(self.root / "templates"),
            "anomaly_res_dir": str(self.root / "anomalies"),
        }}
        with patch("tools.analysis_and_repair.anomaly_detection.load_config", return_value=config), \
             patch("tools.analysis_and_repair.anomaly_detection.process_log_file") as process:
            detector = RunAnomalyDetection(str(self.source), log_path=str(latest))
            detector.batch_process()

        process.assert_called_once()
        self.assertEqual(Path(process.call_args.args[0]), latest)
        self.assertTrue(Path(process.call_args.args[1]).is_relative_to(self.source.parent / "analysis"))

    def test_file_read_and_archive_tools_reject_original_dataset(self):
        private = self.package / "demo.spec"
        self.assertIn("Error", server.get_file_content_tool(str(private)))
        archive = self.package / "source.tar.gz"
        with tarfile.open(archive, "w:gz") as writer:
            writer.add(private, arcname="demo.spec")
        self.assertIn("Error", server.extract_archive_tool(str(self.package)))
        self.assertFalse((self.package / "extracted").exists())
        self.assertIn("Error", server.compress_to_archive_tool(str(self.package)))

    def test_archive_round_trip_stays_in_workspace_and_records_change(self):
        archive = self.source / "source.tar.gz"
        with tarfile.open(archive, "w:gz") as writer:
            writer.add(self.spec, arcname="demo.spec")
        self.assertIn("Successfully extracted", server.extract_archive_tool(str(self.source)))
        extracted = self.source / "extracted" / "demo.spec"
        extracted.write_text("Name: demo\nVersion: 2\n", encoding="utf-8")
        self.assertIn("Success", server.compress_to_archive_tool(str(self.source)))
        self.assertFalse((self.source / "extracted").exists())
        self.assertEqual(server.server_state["modification_history"]["failed_demo"][-1]["file_path"], "source.tar.gz")

    def test_archive_path_traversal_is_rejected(self):
        archive = self.source / "source.tar.gz"
        with tarfile.open(archive, "w:gz") as writer:
            member = tarfile.TarInfo("../escape.txt")
            member.size = 6
            writer.addfile(member, io.BytesIO(b"escape"))
        response = server.extract_archive_tool(str(archive))
        self.assertIn("Error", response)
        self.assertFalse((self.source.parent / "escape.txt").exists())


if __name__ == "__main__":
    unittest.main()
