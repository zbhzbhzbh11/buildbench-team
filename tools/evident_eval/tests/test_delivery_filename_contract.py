"""Exporter and delivery verifier must agree on legal source attachment names."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.evident_eval import controlled_runtime as runtime, source


class DeliveryFilenameContract(unittest.TestCase):
    def fixture(self, root, name='fixture_1.0.orig.tar.xz'):
        workspace = root/'workspace'
        repo = workspace/'work/repo'
        repo.mkdir(parents=True)
        (repo/'fixed.c').write_bytes(b'changed source\n')
        destination = workspace/'output/agent-delivery'
        destination.mkdir(parents=True)
        shutil.copytree(repo, destination/'roundtrip')
        dsc = destination/'fixture.dsc'
        dsc.write_bytes(b'offline identity fixture, no package build\n')
        attachment = destination/name
        attachment.write_bytes(b'exact exported source bytes\n')
        digest = lambda tree: hashlib.sha256(json.dumps(
            source.inventory(tree), sort_keys=True).encode()).hexdigest()
        delivery = dict(status='verified', dsc=str(dsc), dsc_sha256=source.sha(dsc),
            candidate_hash=digest(repo), roundtrip_inventory_sha256=digest(destination/'roundtrip'),
            source_files=[dict(name=name, bytes=attachment.stat().st_size,
                               sha256=source.sha(attachment))])
        return workspace, delivery

    @unittest.skipUnless(os.name == 'posix', 'legal colon filenames require a POSIX filesystem')
    def test_exporter_legal_epoch_attachment_is_accepted_without_repackaging(self):
        for name in ('fixture_1:2.0.orig.tar.xz', 'fixture_1:2.0-1.debian.tar.xz'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                self.assertEqual(source.source_filename(name), name)
                workspace, delivery = self.fixture(Path(directory), name)
                before = copy.deepcopy(delivery)
                try:
                    result = runtime.verified_delivery(workspace, delivery)
                except ValueError as error:
                    self.fail('Exporter-legal, unchanged source attachment rejected: '+str(error))
                self.assertEqual(delivery, before)
                self.assertEqual(result['source_files'], before['source_files'])
                self.assertEqual(result['dsc_sha256'], before['dsc_sha256'])
                self.assertEqual(result['source_origin'], 'agent_budget_delivery')

    def test_path_and_drive_names_still_fail_delivery_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace, delivery = self.fixture(Path(directory))
            for name in ('../outside.tar.xz', '/outside.tar.xz', 'C:outside.tar.xz',
                         'C:/outside.tar.xz', 'sub/file.tar.xz', r'sub\file.tar.xz'):
                with self.subTest(name=name):
                    changed = copy.deepcopy(delivery)
                    changed['source_files'][0]['name'] = name
                    with self.assertRaisesRegex(ValueError, 'agent_delivered_attachment_changed'):
                        runtime.verified_delivery(workspace, changed)


if __name__ == '__main__':
    unittest.main()
