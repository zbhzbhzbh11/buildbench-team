"""Reject plausible metadata when the actual evidence is missing or different."""
import copy
import json
import pathlib
import tempfile
import unittest

from tools.evident_eval.environment_contract import load_catalog, make_contract, compare_observation


def fixture():
    return {'schema_version': 'buildbench.environment-description.v1', 'case_count': 1,
            'runtime': {'platform': 'linux/arm64'}, 'verification': {},
            'environment_set_sha256': 'a'*64, 'suite_id': 'test', 'dataset_version': 'v0.1',
            'cases': [{'case_id': 'one', 'package': {'name': 'toy', 'version': '1:1.0'},
                       'original_platform': {'target_arch': 'x86_64'},
                       'build': {'architecture': 'x86_64', 'jobs': 2, 'backend': 'deb-obs-build'},
                       'default_compilers': [{'command': 'gcc', 'target_executable': 'gcc-13'}],
                       'toolchain_packages': [], 'original_log_toolchain_packages': [],
                       'checksums': {'buildconfig': 'c'*64}, 'dependency_count': 1,
                       'dependencies': [{'package': 'gcc', 'version': '4:13.2', 'arch': 'amd64',
                                         'filename': 'gcc_13.2_amd64.deb', 'sha256': 'b'*64}]}]}


class Contract(unittest.TestCase):
    def load(self, value):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory)/'catalog.json'
            path.write_text(json.dumps(value))
            return load_catalog(path)

    def test_bad_catalogs_rejected(self):
        for mutate in (lambda c: c['cases'].append(copy.deepcopy(c['cases'][0])),
                       lambda c: c.update(case_count=2),
                       lambda c: c['cases'][0]['dependencies'][0].update(sha256='wrong'),
                       lambda c: c['cases'][0]['build'].update(jobs='2')):
            value = fixture(); mutate(value)
            with self.subTest(value=value), self.assertRaises(ValueError): self.load(value)

    def test_invalid_root_hash_and_unsafe_dependency_filename_rejected(self):
        for mutate in (lambda c:c.update(environment_set_sha256='bad'),
                       lambda c:c['runtime'].update(effective_image='not-an-image-id'),
                       lambda c:c['cases'][0]['dependencies'][0].update(filename='../escape.deb')):
            value=fixture();mutate(value)
            with self.assertRaises(ValueError):self.load(value)

    def test_epoch_and_architecture_preserved(self):
        contract = make_contract(self.load(fixture()), 'one')
        self.assertEqual(contract['target_arch'], 'amd64')
        self.assertEqual(contract['dependencies'][0]['version'], '4:13.2')
        self.assertEqual(contract['runtime']['platform'], 'linux/arm64')
        with self.assertRaises(KeyError): make_contract(fixture(), 'riscv64-local')

    def test_metadata_without_bytes_never_verified(self):
        contract = make_contract(fixture(), 'one')
        observation = {'dependencies': copy.deepcopy(contract['dependencies'])}
        report = compare_observation(contract, observation)
        self.assertEqual(report['dependency_status'], 'unverified')
        self.assertIn('resources', report['unknowns'])

    def test_missing_extra_architecture_and_bytes(self):
        contract = make_contract(fixture(), 'one')
        for deps in ([], contract['dependencies']*2,
                     [{**contract['dependencies'][0], 'arch': 'arm64'}],
                     [{**contract['dependencies'][0], 'sha256': 'd'*64}]):
            report = compare_observation(contract, {'dependencies': deps, 'dependency_bytes_verified': True})
            self.assertEqual(report['dependency_status'], 'mismatch')

    def test_compiler_aliases_do_not_hide_different_resolution(self):
        contract = make_contract(fixture(), 'one')
        report = compare_observation(contract, {'target_arch': 'x86_64', 'default_compilers': []})
        self.assertNotIn('target_arch', report['differences'])
        self.assertIn('default_compilers', report['differences'])
        self.assertEqual(report['execution_consistency'], 'known_difference')

    def test_same_name_different_architecture_is_distinct(self):
        value = fixture(); case = value['cases'][0]
        case['dependencies'].append({**case['dependencies'][0], 'arch': 'arm64'})
        case['dependency_count'] = 2
        self.assertEqual(len(make_contract(self.load(value), 'one')['dependencies']), 2)

    def test_identity_ignores_catalog_location_and_records_raw_hash(self):
        one = make_contract(self.load(fixture()), 'one')
        two = make_contract(fixture(), 'one')
        self.assertEqual(one['contract_sha256'], two['contract_sha256'])
        self.assertEqual(len(one['catalog_sha256']), 64)
