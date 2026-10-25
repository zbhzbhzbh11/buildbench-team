import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval.validator import Builder, candidate_digest


class BuilderProfileTests(unittest.TestCase):
    def test_explicit_profile_runs_pinned_offline_target_and_checks_environment(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); repo = root / 'ws/work/repo'
            (repo / 'debian').mkdir(parents=True); (root / 'ws/output').mkdir()
            (repo / 'debian/control').write_text('Source: demo\n')
            import shutil
            shutil.copytree(repo, root / 'ws/original-source')
            case = {'case_id': 'demo', 'package': {'name': 'demo', 'version': '1'},
                    'platform': {'source_arch': 'amd64', 'target_arch': 'riscv64', 'series': 'noble'}}
            profile = {'image': 'sha256:' + '1' * 64, 'architecture': 'riscv64',
                       'distribution': 'ubuntu', 'release': '24.04', 'series': 'noble'}
            commands = []; execute = subprocess.run
            (root/'build-meter.json').write_text(json.dumps({'attempts':[{'note':'架构迁移验证'}]},ensure_ascii=False),encoding='utf-8')
            def run(cmd, **kwargs):
                if cmd[:3] == ['docker', 'image', 'inspect']:
                    return subprocess.CompletedProcess(cmd, 0, json.dumps([{
                        'Architecture': 'riscv64', 'Id': profile['image']}]).encode(), b'')
                if cmd[:2] == ['docker', 'run']:
                    commands.append(cmd)
                    (root / 'ws/output/build-01/phase').write_text('build')
                    return subprocess.CompletedProcess(cmd, 1)
                return execute(cmd, **kwargs)
            try:
                with patch('tools.evident_eval.validator.subprocess.run', side_effect=run):
                    result = Builder(root / 'ws', case, root, environment=profile)(candidate_digest(repo))
            except TypeError:
                self.fail('Builder cannot accept an explicit target environment')
            self.assertEqual(result['status'], 'build_failed')
            command = commands[0]
            self.assertEqual(command[command.index('--platform') + 1], 'linux/riscv64')
            self.assertEqual(command[command.index('--network') + 1], 'none')
            self.assertEqual(command[command.index('--pull') + 1], 'never')
            self.assertIn('--entrypoint', command)
            self.assertEqual(command[command.index('--entrypoint') + 1], '/usr/bin/env')
            self.assertIn('BB_EXPECTED_RELEASE=24.04', command)
            self.assertIn('BB_ALLOW_INSTALL=0', command)
            self.assertEqual(result['image'], profile['image'])

