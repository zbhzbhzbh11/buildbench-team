import importlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class CrossEnvironmentTests(unittest.TestCase):
    def module(self):
        try:
            return importlib.import_module('tools.evident_eval.environment')
        except ImportError:
            self.fail('explicit cross-architecture build environments are missing')

    def profile(self, **updates):
        value = {'image': 'sha256:' + '1' * 64, 'architecture': 'riscv64',
                 'distribution': 'ubuntu', 'release': '24.04', 'series': 'noble',
                 'network': 'none', 'timeout_seconds': 120}
        value.update(updates)
        return value

    def test_pinned_profiles_normalize_and_reject_mismatches(self):
        env = self.module()
        case = {'platform': {'target_arch': 'riscv64', 'distribution': 'ubuntu', 'series': 'noble'}}
        p = env.BuildEnvironment.from_dict(self.profile(), case)
        self.assertEqual(p.platform, 'linux/riscv64')
        self.assertEqual(p.debian_arch, 'riscv64')
        for update in ({'image': 'ubuntu:latest'}, {'architecture': 'arm64'},
                       {'distribution': 'debian'}, {'release': '22.04'},
                       {'network': 'host'}, {'timeout_seconds': -1}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                env.BuildEnvironment.from_dict(self.profile(**update), case)

    def test_alias_case_and_profile_share_canonical_target(self):
        env = self.module()
        p = env.BuildEnvironment.from_dict(self.profile(architecture='arm64'),
                {'platform': {'target_arch': 'aarch64', 'series': 'noble'}})
        self.assertEqual(p.debian_arch, 'arm64')

    def test_custom_manifest_rejects_duplicates_and_preserves_order(self):
        env = self.module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'cases.json'
            rows = [{'case_id': 'a', 'platform': {'source_arch': 'amd64', 'target_arch': 'riscv64'}}]
            p.write_text(json.dumps({'cases': rows}))
            self.assertEqual(list(env.load_cases(p)), ['a'])
            p.write_text(json.dumps({'cases': rows + rows}))
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                env.load_cases(p)

