from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import formal_case_validation as validation


class HistoricalToolchainTests(unittest.TestCase):
    def manifest(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        package = directory / 'fixture-tool_1.0_all.deb'
        package.write_bytes(b'!<arch>\nfixture package bytes\n')
        profile = {'schema_version': 'historical-toolchain.1', 'packages': [{
            'file': package.name, 'sha256': hashlib.sha256(package.read_bytes()).hexdigest(),
            'package': 'fixture-tool', 'version': '1.0', 'architecture': 'all',
        }]}
        manifest = directory / 'manifest.json'
        manifest.write_text(json.dumps(profile), encoding='utf-8')
        return manifest, profile

    def loader(self):
        self.assertTrue(hasattr(validation, 'load_historical_toolchain'), 'optional toolchain manifest loader missing')
        return validation.load_historical_toolchain

    def test_default_script_and_configuration_are_unchanged(self):
        expected_hash = 'c82dcb438db9f20adc576e759e45d891f109b1069ed3a516138f64092e9683b5'
        self.assertEqual(hashlib.sha256(validation.BUILD_SCRIPT.encode()).hexdigest(), expected_hash)
        self.assertEqual(validation.build_configuration(), {
            'schema_version': 'formal-build-configuration.2', 'build_script_sha256': expected_hash,
            'cpus': '2', 'cpuset_cpus': None, 'memory': '4g', 'pids_limit': '1024', 'parallel': 2,
            'source_mount': 'read_only',
            'test_command': 'dpkg-buildpackage -b -uc -us; original Debian test targets',
            'environment': {'DEBIAN_FRONTEND': 'noninteractive', 'DEB_BUILD_OPTIONS': 'parallel=2', 'PYTHONUNBUFFERED': '1'},
        })

    def test_loader_verifies_bytes_without_starting_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest, profile = self.manifest(Path(directory))
            with patch.object(validation.subprocess, 'run', side_effect=AssertionError('no subprocess allowed')):
                bundle = self.loader()(manifest)
            self.assertEqual(bundle['manifest'], profile)
            self.assertEqual(Path(bundle['directory']), manifest.parent.resolve())
            package = manifest.parent / profile['packages'][0]['file']
            package.write_bytes(package.read_bytes() + b'changed')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                self.loader()(manifest)

    def test_manifest_rejects_unsafe_unknown_duplicate_and_unbounded_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest, profile = self.manifest(Path(directory))
            variants = []
            for key, value in [('file', '../escape.deb'), ('file', 'nested/package.deb'),
                               ('file', 'bad;command.deb'), ('sha256', 'A' * 64),
                               ('package', 'fixture;touch'), ('version', '1.0\ncommand'),
                               ('architecture', 'all;command')]:
                bad = copy.deepcopy(profile)
                bad['packages'][0][key] = value
                variants.append(bad)
            variants.extend([dict(profile, unknown=True), dict(profile, packages=[]),
                             dict(profile, packages=profile['packages'] * 2),
                             dict(profile, packages=profile['packages'] * 33)])
            extra = copy.deepcopy(profile)
            extra['packages'][0]['url'] = 'https://example.invalid/package.deb'
            variants.append(extra)
            for bad in variants:
                with self.subTest(manifest=bad):
                    manifest.write_text(json.dumps(bad), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        self.loader()(manifest)

    def test_enabled_configuration_is_bound_and_unknown_fields_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest, profile = self.manifest(Path(directory))
            self.loader()(manifest)
            config = validation.build_configuration(historical_toolchain=profile)
            self.assertEqual(config['historical_toolchain'], profile)
            self.assertNotEqual(config['build_script_sha256'], validation.build_configuration()['build_script_sha256'])
            self.assertEqual(validation.normalize_configuration(config), config)
            with self.assertRaises(ValueError):
                validation.normalize_configuration(dict(config, arbitrary=True))
            bad = copy.deepcopy(config)
            bad['historical_toolchain']['packages'][0]['extra'] = True
            with self.assertRaises(ValueError):
                validation.normalize_configuration(bad)

    def test_command_inserts_overlay_after_dependency_resolution_and_mounts_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, profile = self.manifest(root / 'packages')
            self.loader()(manifest)
            case = {'platform': {'distribution': 'ubuntu', 'series': 'noble', 'target_arch': 'amd64'}}
            default = validation.docker_command(root / 'source', root / 'results', case, 'fixture')
            self.assertEqual(default[-1], validation.execution_script(validation.build_configuration()))
            self.assertFalse(any('historical-toolchain' in argument for argument in default))
            command = validation.docker_command(root / 'source', root / 'results', case, 'fixture',
                                                historical_toolchain_manifest=manifest)
            self.assertIn(str(manifest.parent.resolve()) + ':/historical-toolchain:ro', command)
            script = command[-1]
            self.assertLess(script.index('mk-build-deps --install'), script.index('dpkg -i '))
            self.assertLess(script.index('dpkg -i '), script.index('dpkg-checkbuilddeps || exit 13'))
            self.assertLess(script.index('sha256sum'), script.index('dpkg -i '))
            self.assertNotIn('apt-get', script[script.index('printf historical_toolchain'):script.index('dpkg-checkbuilddeps || exit 13')])
            self.assertEqual(hashlib.sha256(script.encode()).hexdigest(),
                             validation.digest(validation.execution_script(validation.build_configuration(historical_toolchain=profile)).encode()))
            with self.assertRaises(ValueError):
                validation.docker_command(root / 'source', root / 'results', case, 'fixture',
                                          configuration=validation.build_configuration(historical_toolchain=profile))
            wrong = copy.deepcopy(profile)
            wrong['packages'][0]['architecture'] = 'arm64'
            manifest.write_text(json.dumps(wrong), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'architecture'):
                validation.docker_command(root / 'source', root / 'results', case, 'fixture',
                                          historical_toolchain_manifest=manifest)

    def test_invalid_manifest_fails_before_output_copy_meter_or_launch(self):
        from tools.tests.test_formal_validation import FormalValidationTests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module, source, case, output, _ = FormalValidationTests().validation_fixture(root)
            manifest, profile = self.manifest(root / 'packages')
            self.loader()(manifest)
            (manifest.parent / profile['packages'][0]['file']).write_bytes(b'tampered')
            meter = module.BuildMeter(root / 'meter.json')
            candidate = module.tree_digest({'input/' + p: v for p, v in module.tree_state(source).items()})
            env = {'target_arch': 'aarch64'}
            env_hash = module.digest((json.dumps(env, ensure_ascii=False, indent=2) + '\n').encode())
            with patch.object(module.subprocess, 'run', side_effect=AssertionError('must not launch')):
                with self.assertRaises(ValueError):
                    module.validate_target(source, case, output, meter, candidate, env_hash, environment=env,
                                           historical_toolchain_manifest=manifest)
            self.assertFalse(output.exists())
            self.assertEqual(meter.summary()['build_calls'], 0)

    def test_validation_binds_staged_bytes_and_observed_package_identity(self):
        from tools.tests.test_formal_validation import FormalValidationTests
        for observed_version in ('1.0', '9.9'):
            with self.subTest(observed_version=observed_version), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                module, source, case, output, commands = FormalValidationTests().validation_fixture(root)
                manifest, profile = self.manifest(root / 'packages')
                self.loader()(manifest)
                meter = module.BuildMeter(root / 'meter.json')
                candidate = module.tree_digest({'input/' + p: v for p, v in module.tree_state(source).items()})
                env = {'target_arch': 'aarch64'}
                env_hash = module.digest((json.dumps(env, ensure_ascii=False, indent=2) + '\n').encode())
                def run(command, **kwargs):
                    result = commands(command, **kwargs)
                    if command[:2] == ['docker', 'run']:
                        artifacts = output / 'artifacts'
                        (artifacts / 'historical-toolchain-installed.txt').write_text('fixture-tool\t' + observed_version + '\tall\n')
                        (artifacts / 'historical-toolchain-manifest.json').write_text(json.dumps(profile))
                        item = profile['packages'][0]
                        (artifacts / 'historical-toolchain-package-sha256.txt').write_text(item['sha256'] + '  /historical-toolchain/' + item['file'] + '\n')
                    return result
                with patch.object(module.subprocess, 'run', side_effect=run):
                    result = module.validate_target(source, case, output, meter, candidate, env_hash, environment=env,
                                                    historical_toolchain_manifest=manifest)
                self.assertEqual(result['status'], 'success' if observed_version == '1.0' else 'invalid_artifacts')
                staged = output / 'historical-toolchain' / profile['packages'][0]['file']
                self.assertEqual(module.file_digest(staged), profile['packages'][0]['sha256'])
                self.assertEqual(result['build_configuration']['historical_toolchain'], profile)
                if observed_version == '1.0':
                    self.assertIn('historical-toolchain-installed.txt', result['toolchain'])

    @unittest.skipUnless(os.name == 'posix', 'Behavioral hook fixture runs on Linux')
    def test_hook_checks_hash_metadata_install_and_actual_identity_before_continuing(self):
        for failure in ('none', 'hash', 'metadata', 'metadata_exit', 'install', 'installed_status_exit',
                        'installed_version', 'installed_architecture'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest, profile = self.manifest(root / 'packages')
                self.loader()(manifest)
                results = root / 'results'
                results.mkdir()
                fake = root / 'commands'
                fake.mkdir()
                command_scripts = {
                    'dpkg-deb': '''case "$3" in
Package) printf fixture-tool;;
Version) if [ "$FAILURE" = metadata ]; then printf 9.9; else printf 1.0; fi;;
Architecture) printf all;;
esac
if [ "$FAILURE" = metadata_exit ]; then exit 18; fi
''',
                    'dpkg': '''printf 'install\n' >> "$HOOK_LOG"
if [ "$FAILURE" = install ]; then exit 17; fi
''',
                    'dpkg-query': '''case "$2" in
*Status*) printf 'install ok installed'; if [ "$FAILURE" = installed_status_exit ]; then exit 19; fi;;
*Version*)
 if [ "$FAILURE" = installed_version ]; then version=9.9; else version=1.0; fi
 if [ "$FAILURE" = installed_architecture ]; then arch=arm64; else arch=all; fi
 printf 'fixture-tool\t%s\t%s\n' "$version" "$arch";;
esac
''',
                }
                for name, script in command_scripts.items():
                    path = fake / name
                    path.write_text('#!/bin/sh\nset -eu\n' + script)
                    path.chmod(0o755)
                if failure == 'hash':
                    (manifest.parent / profile['packages'][0]['file']).write_bytes(b'changed')
                hook = validation.historical_toolchain_hook(profile)
                hook = re.sub(r'(?<![\w/.-])/historical-toolchain', lambda _: str(manifest.parent), hook)
                hook = hook.replace('/results/', str(results) + '/')
                environment = {**os.environ, 'PATH': str(fake) + os.pathsep + os.environ['PATH'],
                               'FAILURE': failure, 'HOOK_LOG': str(root / 'log')}
                run = subprocess.run(['sh', '-c', 'set -eu\n' + hook + '\nprintf continued >> "$HOOK_LOG"'],
                                     env=environment, capture_output=True, text=True)
                log = (root / 'log').read_text() if (root / 'log').exists() else ''
                self.assertEqual(run.returncode, 0 if failure == 'none' else 14, run.stderr)
                self.assertEqual('continued' in log, failure == 'none')
                if failure in ('hash', 'metadata', 'metadata_exit'):
                    self.assertNotIn('install', log)


if __name__ == '__main__':
    unittest.main()
