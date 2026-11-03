"""Manifest policy applies to actual writes, including multi-file transactions."""
import json
import tempfile
import unittest
from pathlib import Path
from src.case_loader import Workspace
from src.common import AgentError, digest
from src.source_tools import SourceTools


class ManifestPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        for name in ('input','work/repo/input','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/task.json').write_text(json.dumps({'case_id':'policy-fixture'}))
        (self.root/'input/initial-build.log').write_text('error: invalid value\n')
        self.manifest=self.root/'work/repo/manifest.json'
        self.manifest.write_text(json.dumps({'package_type':'deb','build':{'architecture':'arm64'},
            'patch_policy':{'allowed_paths':['input/**'],'forbidden_paths':['input/private/**']}}))
        for path in ('value.c','private/secret.c'):
            p=self.root/'work/repo/input'/path;p.parent.mkdir(exist_ok=True);p.write_bytes(b'int value = 1;\n')

    def tools(self):return SourceTools(Workspace.load(self.root,development=False),self.root/'output/state')

    def edit(self,path):
        return {'kind':'edit','path':path,'expected_sha256':digest(b'int value = 1;\n'),
                'old_text':'value = 1','new_text':'value = 2','reason':'Fix observed value'}

    def test_allowed_write_and_manifest_architecture_are_loaded(self):
        ws=Workspace.load(self.root,development=False)
        self.assertEqual(ws.metadata['build']['architecture'],'arm64')
        tools=self.tools();tools.read_file('input/value.c');tools.apply_edits([self.edit('input/value.c')])
        self.assertIn('value = 2',(self.root/'work/repo/input/value.c').read_text())

    def test_forbidden_wins_and_transaction_leaves_every_file_intact(self):
        tools=self.tools()
        for p in ('input/value.c','input/private/secret.c'):tools.read_file(p)
        with self.assertRaisesRegex(AgentError,'[Pp]atch policy'):
            tools.apply_edits([self.edit('input/value.c'),self.edit('input/private/secret.c')])
        self.assertIn('value = 1',(self.root/'work/repo/input/value.c').read_text())

    def test_forbidden_creation_is_rejected(self):
        with self.assertRaisesRegex(AgentError,'[Pp]atch policy'):
            self.tools().apply_edits([{'kind':'create','path':'input/private/new.c','content':'int x;\n','reason':'new helper'}])

    def test_malformed_manifest_policy_cannot_silently_disable_protection(self):
        for value in ({'allowed_paths':['../**'],'forbidden_paths':[]},
                      {'allowed_paths':'input/**','forbidden_paths':[]},None):
            self.manifest.write_text(json.dumps({'patch_policy':value}))
            with self.assertRaises(AgentError):Workspace.load(self.root,development=False)

    def test_legacy_case_without_manifest_still_loads(self):
        self.manifest.unlink();self.assertIsNone(getattr(Workspace.load(self.root,development=False),'patch_policy',None))

    def test_restart_cannot_replace_the_original_policy(self):
        self.tools()
        self.manifest.write_text(json.dumps({'patch_policy':{'allowed_paths':['input/**'],'forbidden_paths':[]}}))
        with self.assertRaisesRegex(AgentError,'[Pp]atch policy'):self.tools()

    def test_manifest_changed_after_load_cannot_authorize_a_write(self):
        tools=self.tools();tools.read_file('input/value.c')
        self.manifest.write_text('{}')
        with self.assertRaisesRegex(AgentError,'[Mm]anifest'):tools.apply_edits([self.edit('input/value.c')])


if __name__=='__main__':unittest.main()
