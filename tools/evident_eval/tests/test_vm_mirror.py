"""Local synthetic source trees and receipt fixtures only."""
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class MirrorTests(unittest.TestCase):
    def module(self):
        spec = importlib.util.find_spec('tools.evident_eval.vm_mirror')
        self.assertIsNotNone(spec, 'verified Linux source mirror support is missing')
        return importlib.import_module('tools.evident_eval.vm_mirror')

    def fixture(self, root):
        ws = root/'workspace'
        maps = {}
        for prefix, data in (('original-source', b'before\n'), ('work/repo', b'after\n'),
                             ('output/agent-delivery/roundtrip', b'after\n')):
            tree = ws/prefix; tree.mkdir(parents=True)
            (tree/'plain.json').write_bytes(data)
            (tree/'executable').write_bytes(b'#!/bin/sh\n')
            maps[prefix] = {'plain.json': {'sha256': sha(tree/'plain.json'), 'executable': False},
                            'executable': {'sha256': sha(tree/'executable'), 'executable': True}}
        receipt = {'schema': 'evident-vm-agent-receipt-v1', 'attempt_id': 'a'*32,
                   'case_id': 'fixture-case', 'round': 1, 'request_sha256': 'b'*64,
                   'workspace': '/guest/job/workspace', 'binding': {'session_id': 'fixture-session'},
                   'original_inventory': maps['original-source'], 'candidate_inventory': maps['work/repo'],
                   'roundtrip_inventory': maps['output/agent-delivery/roundtrip'], 'files': []}
        for path in sorted(ws.rglob('*')):
            if path.is_file():
                plain = path.name == 'plain.json'
                receipt['files'].append({'path': path.relative_to(root).as_posix(),
                    'bytes': path.stat().st_size, 'sha256': sha(path), 'mode': 0o644 if plain else 0o755})
        raw = root/'raw-receipt.json'; raw.write_text(json.dumps(receipt), encoding='utf-8')
        ref = {'path': str(raw), 'sha256': sha(raw)}
        return ws, receipt, ref

    def test_bound_inventory_uses_verified_linux_modes_and_rechecks_bytes(self):
        from tools.evident_eval.source import inventory
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp)); tree = ws/'work/repo'
            mod.bind_posix_inventory(tree, receipt['candidate_inventory'], ref)
            self.assertEqual(inventory(tree), receipt['candidate_inventory'])
            self.assertFalse((tree/'.vm-posix-inventories.json').exists())
            self.assertTrue((tree.parent/'.vm-posix-inventories.json').is_file())
            (tree/'plain.json').write_bytes(b'changed source\n')
            with self.assertRaises(ValueError):
                inventory(tree)

    def test_tampered_raw_receipt_or_invented_modes_are_rejected(self):
        from tools.evident_eval.source import inventory
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp)); tree = ws/'work/repo'
            invented = {**receipt['candidate_inventory'], 'plain.json': {
                **receipt['candidate_inventory']['plain.json'], 'executable': True}}
            with self.assertRaises(ValueError):
                mod.bind_posix_inventory(tree, invented, ref)
            mod.bind_posix_inventory(tree, receipt['candidate_inventory'], ref)
            Path(ref['path']).write_text('{}')
            with self.assertRaises(ValueError):
                inventory(tree)

    def test_copy_propagates_proof_without_editing_source_files(self):
        from tools.evident_eval.source import inventory
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp)); source = ws/'work/repo'
            mod.bind_posix_inventory(source, receipt['candidate_inventory'], ref)
            copied = ws/'copied'; shutil.copytree(source, copied)
            self.assertTrue(mod.copy_posix_inventory(source, copied))
            self.assertEqual(inventory(copied), receipt['candidate_inventory'])
            self.assertEqual((copied/'plain.json').read_bytes(), b'after\n')

    def test_import_verifies_all_source_files_and_binds_three_inventories(self):
        from tools.evident_eval.source import inventory
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp))
            imported = mod.import_workspace(ref, Path(tmp), expected_request_sha256='b'*64)
            self.assertEqual(imported['workspace'], str(ws))
            self.assertEqual(inventory(ws/'original-source'), receipt['original_inventory'])
            self.assertEqual(inventory(ws/'work/repo'), receipt['candidate_inventory'])
            self.assertEqual(inventory(ws/'output/agent-delivery/roundtrip'), receipt['roundtrip_inventory'])
            self.assertEqual((ws/'work/repo/plain.json').read_bytes(), b'after\n')
            self.assertEqual(Path(ref['path']).read_text(), json.dumps(receipt))

    def test_missing_attachment_or_mode_proof_mismatch_rejects_import(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp))
            receipt['files'][0]['mode'] = 0o644
            raw = Path(ref['path']); raw.write_text(json.dumps(receipt)); ref['sha256'] = sha(raw)
            with self.assertRaises(ValueError):
                mod.import_workspace(ref, Path(tmp), expected_request_sha256='b'*64)

    def test_unlisted_workspace_json_is_rejected_before_host_derives_inputs(self):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp))
            (ws/'input').mkdir(); (ws/'input/unlisted.json').write_text('{"path":"injected"}')
            with self.assertRaises(ValueError):
                mod.import_workspace(ref, Path(tmp), expected_request_sha256='b'*64)

    def test_clean_replay_keeps_linux_mode_proof_on_all_copies(self):
        from tools.evident_eval.source import inventory, clean_replay
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
            mod = self.module(); ws, receipt, ref = self.fixture(Path(tmp))
            mod.bind_posix_inventory(ws/'original-source', receipt['original_inventory'], ref)
            mod.bind_posix_inventory(ws/'work/repo', receipt['candidate_inventory'], ref)
            result = clean_replay(ws, ws/'output/replay-fixture')
            self.assertTrue(result['verified'])
            replay = ws/'output/replay-fixture'
            self.assertEqual(inventory(replay/'original'), receipt['original_inventory'])
            self.assertEqual(inventory(replay/'repaired'), receipt['candidate_inventory'])
            self.assertEqual(inventory(replay/'replay'), receipt['candidate_inventory'])
            self.assertTrue(clean_replay(ws, replay)['verified'])


if __name__ == '__main__':
    unittest.main()
