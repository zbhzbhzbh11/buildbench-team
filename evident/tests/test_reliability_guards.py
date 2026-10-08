import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server


class ReliabilityGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        data = root / 'data' / 'failed_demo'
        data.mkdir(parents=True)
        (data / 'demo.spec').write_text('Name: demo\nVersion: 1\n%define pythons python313\n%check\npytest tests\n', encoding='utf-8')
        for value in server.server_state.values():
            value.clear()
        (root / 'results').mkdir()
        init = json.loads(server.init_package_environment_tool(str(data.parent), 'failed_demo', str(root / 'work'), str(root / 'results')))
        self.source = Path(init['package_path'])
        self.archive = self.source / 'source.tar.gz'
        with tarfile.open(self.archive, 'w:gz') as writer:
            for name, content in [('demo/main.py', b'value = 1\n'), ('demo/tests/test_main.py', b'def test_main():\n    assert value == 1\n')]:
                member = tarfile.TarInfo(name)
                member.mode = 0o755 if name.endswith('main.py') else 0o644
                member.size = len(content)
                writer.addfile(member, io.BytesIO(content))

    def test_failed_extraction_does_not_leave_repackable_partial_source(self):
        original = self.archive.read_bytes()
        def partial_extract(_tar, path, *args, **kwargs):
            p = Path(path)
            p.mkdir(exist_ok=True)
            (p / 'partial.txt').write_text('partial')
            raise OSError('simulated path failure')
        with patch.object(tarfile.TarFile, 'extractall', partial_extract):
            response = server.extract_archive_tool(str(self.source))
        self.assertIn('failed', response.lower())
        self.assertFalse((self.source / 'extracted').exists())
        self.assertIn('Error', server.compress_to_archive_tool(str(self.source)))
        self.assertEqual(self.archive.read_bytes(), original)

    def test_unregistered_extracted_directory_is_not_repacked(self):
        (self.source / 'extracted').mkdir()
        (self.source / 'extracted' / 'partial.txt').write_text('partial')
        original = self.archive.read_bytes()
        self.assertIn('Error', server.compress_to_archive_tool(str(self.source)))
        self.assertEqual(self.archive.read_bytes(), original)

    def test_missing_member_blocks_repack_without_overwriting_original(self):
        server.extract_archive_tool(str(self.source))
        (self.source / 'extracted' / 'demo/main.py').unlink()
        original = self.archive.read_bytes()
        self.assertIn('failed', server.compress_to_archive_tool(str(self.source)).lower())
        self.assertEqual(self.archive.read_bytes(), original)

    def test_successful_roundtrip_preserves_content_names_and_modes(self):
        with tarfile.open(self.archive) as original:
            expected = {m.name: (m.mode, original.extractfile(m).read()) for m in original if m.isfile()}
        self.assertIn('Successfully', server.extract_archive_tool(str(self.source)))
        self.assertIn('Success', server.compress_to_archive_tool(str(self.source)))
        with tarfile.open(self.archive) as candidate:
            actual = {m.name: (m.mode, candidate.extractfile(m).read()) for m in candidate if m.isfile()}
        self.assertEqual(actual, expected)

    def test_tar_directory_members_work_with_windows_extended_paths(self):
        with tarfile.open(self.archive, 'w:gz') as writer:
            directory = tarfile.TarInfo('demo/nested/tests')
            directory.type = tarfile.DIRTYPE
            writer.addfile(directory)
            file = tarfile.TarInfo('demo/nested/tests/test_ok.py')
            file.size = 4
            writer.addfile(file, io.BytesIO(b'pass'))
        result = server.extract_archive_tool(str(self.source))
        self.assertIn('Successfully', result)
        self.assertEqual((self.source / 'extracted/demo/nested/tests/test_ok.py').read_bytes(), b'pass')

    def test_test_input_change_is_not_repacked_as_valid_repair(self):
        server.extract_archive_tool(str(self.source))
        (self.source / 'extracted/demo/tests/test_main.py').write_text('def test_main():\n    assert value == 2\n')
        original = self.archive.read_bytes()
        result = server.compress_to_archive_tool(str(self.source))
        self.assertIn('review', result.lower())
        self.assertEqual(self.archive.read_bytes(), original)

    def test_local_patch_requires_hash_and_unique_old_text(self):
        p = self.source / 'demo.spec'
        before = p.read_bytes()
        result = json.loads(server.apply_text_edits_tool(str(p), 'bad-hash', [{'old_text': 'Version: 1', 'new_text': 'Version: 2'}]))
        self.assertFalse(result['success'])
        self.assertEqual(p.read_bytes(), before)
        result = json.loads(server.apply_text_edits_tool(str(p), hashlib.sha256(before).hexdigest(), [{'old_text': 'Version: 1', 'new_text': 'Version: 2'}]))
        self.assertTrue(result['success'])
        self.assertIn('Version: 2', p.read_text())

    def test_python_downgrade_is_rejected_before_file_write(self):
        p = self.source / 'demo.spec'
        before = p.read_bytes()
        result = json.loads(server.apply_text_edits_tool(str(p), hashlib.sha256(before).hexdigest(), [{'old_text': 'python313', 'new_text': 'python311'}]))
        self.assertFalse(result['success'])
        self.assertEqual(p.read_bytes(), before)

    def test_new_test_skip_is_rejected_before_file_write(self):
        p = self.source / 'demo.spec'
        before = p.read_bytes()
        result = json.loads(server.apply_text_edits_tool(str(p), hashlib.sha256(before).hexdigest(), [{'old_text': 'pytest tests', 'new_text': 'pytest tests --ignore=tests/test_main.py'}]))
        self.assertFalse(result['success'])
        self.assertEqual(p.read_bytes(), before)

    def test_changed_existing_test_patch_requires_review(self):
        from tools.repair.edit_guard import review_change, EditRejected
        before = '--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -1 +1 @@\n-assert f() == 1\n+assert f() == 2\n'
        with self.assertRaises(EditRejected):
            review_change('existing.patch', before, before.replace('+assert f() == 2', '+assert f() == 3'))

    def test_commenting_test_command_with_check_section_retained_is_rejected(self):
        from tools.repair.edit_guard import review_change, EditRejected
        before = 'Name: demo\n%check\n%pytest\n%files\n'
        with self.assertRaises(EditRejected):
            review_change('demo.spec', before, before.replace('%pytest', '# %pytest'))

    def test_one_legacy_assertion_can_be_updated_without_changing_other_tests(self):
        from tools.repair.edit_guard import review_change
        before = 'self.assertEquals(x, 1)\nself.assertEquals(y, 2)\n'
        review_change('tests/test_a.py', before, before.replace('assertEquals', 'assertEqual', 1))

    def test_actual_build_is_persisted_before_return(self):
        p = self.source / 'demo.spec'
        p.write_text(p.read_text().replace('Version: 1', 'Version: 2'))
        def fake_build(source, name, output):
            output.mkdir(parents=True)
            (output / 'build.log').write_text('compiler error')
            return {'status': 'failed', 'log_path': str(output / 'build.log'), 'exit_code': 1}
        with patch.object(server, 'get_validator_backend', return_value='docker'), patch.object(server, 'check_main_result', side_effect=fake_build):
            result = json.loads(server.check_build_result(str(self.source), 'failed_demo'))
        stored = Path(result['result_path'])
        self.assertTrue(stored.is_file())
        self.assertTrue(result['build_executed'])
        self.assertEqual(json.loads(stored.read_text())['candidate_sha256'], result['candidate_sha256'])

    def test_control_feedback_is_explicitly_not_a_build(self):
        (self.source / 'extracted').mkdir()
        result = json.loads(server.check_build_result(str(self.source), 'failed_demo'))
        self.assertFalse(result['build_executed'])

    def test_result_save_failure_does_not_repeat_the_actual_build(self):
        p = self.source / 'demo.spec'
        p.write_text(p.read_text().replace('Version: 1', 'Version: 2'))
        with patch.object(server, 'get_validator_backend', return_value='docker'), \
             patch.object(server, 'check_main_result', return_value={'status': 'failed'}) as build, \
             patch.object(server, 'save_json', side_effect=OSError('disk full')):
            first = json.loads(server.check_build_result(str(self.source), 'failed_demo'))
            server.check_build_result(str(self.source), 'failed_demo')
        self.assertEqual(first['status'], 'environment_error')
        self.assertEqual(build.call_count, 1)

    def test_changed_source_during_build_is_not_reported_as_success(self):
        p = self.source / 'demo.spec'
        p.write_text(p.read_text().replace('Version: 1', 'Version: 2'))
        def fake_build(source, name, output):
            p.write_text(p.read_text().replace('Version: 2', 'Version: 3'))
            return {'status': 'succeeded', 'artifacts_checked': True}
        with patch.object(server, 'get_validator_backend', return_value='docker'), patch.object(server, 'check_main_result', side_effect=fake_build):
            result = json.loads(server.check_build_result(str(self.source), 'failed_demo'))
        self.assertNotEqual(result['status'], 'succeeded')

    def test_compression_write_failure_preserves_the_archive(self):
        server.extract_archive_tool(str(self.source))
        original = self.archive.read_bytes()
        with patch.object(tarfile.TarFile, 'addfile', side_effect=OSError('disk full')):
            result = server.compress_to_archive_tool(str(self.source))
        self.assertIn('failed', result.lower())
        self.assertEqual(self.archive.read_bytes(), original)
        self.assertTrue((self.source / 'extracted').is_dir())

    def test_repeated_old_fragment_does_not_modify_the_file(self):
        p = self.source / 'demo.spec'
        before = p.read_bytes()
        result = json.loads(server.apply_text_edits_tool(str(p), hashlib.sha256(before).hexdigest(), [{'old_text': 'demo', 'new_text': 'new'}]))
        # A unique fragment may be edited; an ambiguous fragment must never be guessed.
        self.assertTrue(result['success'])
        before = p.read_bytes()
        result = json.loads(server.apply_text_edits_tool(str(p), hashlib.sha256(before).hexdigest(), [{'old_text': '\n', 'new_text': '\n# comment\n'}]))
        self.assertFalse(result['success'])
        self.assertEqual(p.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
