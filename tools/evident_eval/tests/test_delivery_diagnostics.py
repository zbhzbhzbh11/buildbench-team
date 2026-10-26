"""Offline failure receipts: bounded facts, never arbitrary exception/log text."""
import hashlib
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import controlled_runtime as runtime, source


class DeliveryDiagnostics(unittest.TestCase):
    def failure(self, root, error, log_name='source-build.log', content=None):
        workspace = pathlib.Path(root)/'workspace'
        destination = workspace/'output/agent-delivery'
        destination.mkdir(parents=True, exist_ok=True)
        if content is not None:
            (destination/log_name).write_bytes(content)
        with patch.object(source, 'export_worktree', side_effect=error) as exporter:
            result = runtime._export_candidate(workspace, {'controlled_runtime': {}})
        self.assertEqual(exporter.call_count, 1)
        self.assertEqual(result['status'], 'failed')
        return workspace, destination, result

    def test_source_command_failure_binds_log_and_explains_malformed_diff(self):
        with tempfile.TemporaryDirectory() as root:
            destination = pathlib.Path(root)/'workspace/output/agent-delivery'
            log = destination/'source-build.log'
            raw = (b'dpkg-source: error: unexpected end of diff secret.patch\n'
                   b'Authorization: Bearer synthetic-private-value\n')
            ws, _, result = self.failure(root, ValueError('source_command_failed:'+str(log)), content=raw)
            self.assertEqual(result['stage'], 'source_export')
            self.assertEqual(result['error'], 'source_command_failed')
            self.assertEqual(result['detail_code'], 'unexpected_end_of_diff')
            self.assertIn('unexpected end of diff', result['summary'])
            self.assertEqual(result['log'], 'output/agent-delivery/source-build.log')
            self.assertEqual(result['log_sha256'], hashlib.sha256(raw).hexdigest())
            self.assertEqual(result['log_bytes'], len(raw))
            serialized = json.dumps(result)
            for private in ('synthetic-private-value', 'secret.patch', str(ws)):
                self.assertNotIn(private, serialized)

    def test_roundtrip_failure_has_its_own_phase_and_numeric_line_detail(self):
        with tempfile.TemporaryDirectory() as root:
            log = pathlib.Path(root)/'workspace/output/agent-delivery/roundtrip.log'
            _, _, result = self.failure(root, ValueError('source_command_failed:'+str(log)),
                'roundtrip.log', b'patch: **** malformed patch at line 24: +secret-value\n')
            self.assertEqual(result['stage'], 'source_roundtrip_unpack')
            self.assertEqual(result['detail_code'], 'malformed_patch')
            self.assertIn('line 24', result['summary'])
            self.assertNotIn('secret-value', json.dumps(result))
            self.assertEqual(result['log'], 'output/agent-delivery/roundtrip.log')

    def test_known_identity_failure_is_distinct_from_patch_syntax(self):
        with tempfile.TemporaryDirectory() as root:
            _, _, result = self.failure(root, ValueError('package_identity_changed'), content=b'export finished\n')
            self.assertEqual(result['stage'], 'source_identity')
            self.assertEqual(result['error'], 'package_identity_changed')
            self.assertEqual(result['log'], 'output/agent-delivery/source-build.log')
            self.assertNotIn('malformed', result['summary'])

    def test_warning_mentioning_patch_error_does_not_override_real_io_failure(self):
        with tempfile.TemporaryDirectory() as root:
            log = pathlib.Path(root)/'workspace/output/agent-delivery/source-build.log'
            _, _, result = self.failure(root, ValueError('source_command_failed:'+str(log)),
                content=b'dpkg-source: warning: note says unexpected end of diff\ndpkg-source: error: disk I/O failure\n')
            self.assertNotIn('detail_code', result)
            self.assertEqual(result['summary'], 'Source package command failed.')

    def test_warning_filename_is_not_a_numeric_patch_error_location(self):
        with tempfile.TemporaryDirectory() as root:
            log = pathlib.Path(root)/'workspace/output/agent-delivery/source-build.log'
            _, _, result = self.failure(root, ValueError('source_command_failed:'+str(log)),
                content=b'warning: filename contains malformed patch at line 321\nerror: missing compiler\n')
            self.assertNotIn('detail_code', result)
            self.assertNotIn('line 321', result['summary'])

    def test_unknown_exception_text_and_url_are_never_copied(self):
        with tempfile.TemporaryDirectory() as root:
            _, _, result = self.failure(root, ValueError('https://user:password@host/?token=synthetic-secret'))
            self.assertEqual(result['reason'], 'ValueError')
            self.assertEqual(result['error'], 'source_delivery_exception')
            self.assertEqual(result['stage'], 'source_delivery')
            self.assertEqual(result['log_status'], 'unavailable')
            self.assertNotIn('password', json.dumps(result))
            self.assertNotIn('synthetic-secret', json.dumps(result))

    def test_outside_log_reference_is_not_opened_or_exposed(self):
        with tempfile.TemporaryDirectory() as root:
            outside = pathlib.Path(root)/'private.log'
            outside.write_bytes(b'malformed patch at line 99: private-secret\n')
            _, _, result = self.failure(root, ValueError('source_command_failed:'+str(outside)))
            self.assertEqual(result['log_status'], 'unavailable')
            self.assertNotIn('log_sha256', result)
            self.assertNotIn('private', json.dumps(result))
            self.assertNotIn('line 99', result['summary'])

    @unittest.skipIf(os.name == 'nt', 'link permissions tested on Linux')
    def test_symlink_log_or_parent_is_not_followed(self):
        for parent_link in (False, True):
            with self.subTest(parent_link=parent_link), tempfile.TemporaryDirectory() as root:
                ws = pathlib.Path(root)/'workspace'
                outside = pathlib.Path(root)/'outside'
                outside.mkdir(); (outside/'source-build.log').write_bytes(b'malformed patch at line 99\n')
                (ws/'output').mkdir(parents=True)
                dest = ws/'output/agent-delivery'
                if parent_link:
                    dest.symlink_to(outside, target_is_directory=True)
                else:
                    dest.mkdir(); (dest/'source-build.log').symlink_to(outside/'source-build.log')
                _, _, result = self.failure(root, ValueError('source_command_failed:'+str(dest/'source-build.log')))
                self.assertEqual(result['log_status'], 'unavailable')
                self.assertNotIn('log_sha256', result)

    def test_missing_log_is_unavailable_not_an_invented_patch_diagnosis(self):
        with tempfile.TemporaryDirectory() as root:
            log = pathlib.Path(root)/'workspace/output/agent-delivery/source-build.log'
            _, _, result = self.failure(root, ValueError('source_command_failed:'+str(log)))
            self.assertEqual(result['log_status'], 'unavailable')
            self.assertNotIn('detail_code', result)
            self.assertEqual(result['error'], 'source_command_failed')

    def test_timeout_and_missing_environment_are_not_reported_as_bad_patches(self):
        for error in (TimeoutError('private-timeout'), FileNotFoundError('private-tool')):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as root:
                _, _, result = self.failure(root, error)
                self.assertEqual(result['reason'], type(error).__name__)
                self.assertNotIn('malformed', result['summary'])
                self.assertNotIn('private', json.dumps(result))
        with tempfile.TemporaryDirectory() as root:
            _, _, result = self.failure(root, TimeoutError('private-timeout'))
            self.assertEqual(result['error'], 'source_delivery_timeout')

    def test_hard_agent_deadline_still_bypasses_ordinary_export_handler(self):
        with tempfile.TemporaryDirectory() as root:
            ws = pathlib.Path(root)
            with patch.object(source, 'export_worktree', side_effect=runtime.AgentExpired()):
                with self.assertRaises(runtime.AgentExpired):
                    runtime._export_candidate(ws, {'controlled_runtime': {}})


if __name__ == '__main__':
    unittest.main()
