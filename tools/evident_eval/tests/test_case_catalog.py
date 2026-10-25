import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tools.evident_eval import case_catalog as c


def file_ref(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data)
    return dict(path=str(path.resolve()),bytes=len(data),sha256=hashlib.sha256(data).hexdigest())


def fixture(root, count=1):
    script=file_ref(root/'build.sh',b'#!/bin/sh\nexit 0\n')
    source=file_ref(root/'sources.zip',b'isolated source fixture')
    rows=[]
    for i in range(count):
        cid='fixture-%03d'%i
        arch='aarch64' if i%2==0 else 'x86_64'
        expected={'binary':['fixture_*.deb']}
        manifest=file_ref(root/(cid+'.json'),json.dumps(dict(case_id=cid,
            build=dict(architecture=arch,jobs=2,timeout_seconds=60),expected_artifacts=expected)).encode())
        dependencies=file_ref(root/(cid+'-deps.json'),json.dumps(dict(
            schema='buildbench-dependency-lock-v1',case_id=cid,architecture=arch,files=[])).encode())
        rows.append(dict(case_id=cid,source=source,manifest=manifest,dependencies=dependencies,
            original_tree_sha256='0'*64,allowed_paths=['debian/','src/'],
            build=dict(type='vm-script-single-v1' if i%2==0 else 'vm-script-case-v1',
                script=script,image_id='sha256:'+'a'*64,image_platform='linux/arm64',architecture=arch,
                cpu=dict(mode='qemu',model='max',qemu_sha256='b'*64) if i%2==0 else dict(mode='native',model=None),
                jobs=2,timeout_seconds=60,outer_timeout_seconds=120,parameters=[],expected_artifacts=expected)))
    catalog=dict(schema=c.SCHEMA,catalog_id='offline-fixture',cases=rows)
    policy=dict(schema=c.POLICY,allowed_roots=[str(root.resolve())],
        case_bindings={row['case_id']:c.digest(row) for row in rows})
    return catalog,policy


class CatalogTests(unittest.TestCase):
    def test_200_configs_use_two_routes_and_no_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp),200)
            result=c.inspect_catalog(catalog,policy)
            self.assertEqual(len(result['cases']),200)
            self.assertEqual({r['status'] for r in result['cases']},{'configuration_checked'})
            self.assertFalse(result['execution_started'])
            self.assertEqual(result['real_environment_validated'],0)

    def test_untrusted_complete_marker_does_not_grant_qualification(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            catalog['cases'][0]['complete']=True
            result=c.inspect_catalog(catalog,policy)
            self.assertEqual(result['cases'][0]['status'],'blocked')
            self.assertIn('policy_case_binding',result['cases'][0]['reason'])

    def test_missing_material_and_changed_identity_have_explicit_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp),2)
            Path(catalog['cases'][0]['manifest']['path']).unlink()
            Path(catalog['cases'][1]['dependencies']['path']).write_text('changed')
            result=c.inspect_catalog(catalog,policy)
            self.assertIn('missing_material',result['cases'][0]['reason'])
            self.assertIn('material_identity',result['cases'][1]['reason'])

    def test_path_traversal_outside_policy_and_incomplete_cpu_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            for change in ('traversal','outside','cpu','arch'):
                row=copy.deepcopy(catalog['cases'][0])
                if change=='traversal':row['allowed_paths']=['../escape']
                if change=='outside':row['source']['path']=str(Path(tmp).parent/'secret.zip')
                if change=='cpu':row['build']['cpu']={'mode':'qemu'}
                if change=='arch':row['build']['architecture']='guess-me'
                policy['case_bindings'][row['case_id']]=c.digest(row)
                result=c.inspect_catalog({**catalog,'cases':[row]},policy)
                self.assertEqual(result['cases'][0]['status'],'blocked',change)

    def test_manifest_cannot_silently_change_official_jobs_or_architecture(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            catalog['cases'][0]['build']['jobs']=1
            policy['case_bindings']['fixture-000']=c.digest(catalog['cases'][0])
            result=c.inspect_catalog(catalog,policy)
            self.assertIn('manifest_build_mismatch',result['cases'][0]['reason'])

    def test_unknown_schema_and_duplicate_cases_are_refused(self):
        with self.assertRaisesRegex(ValueError,'schema'):c.inspect_catalog({'schema':'new'}, {})
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            catalog['cases']*=2
            with self.assertRaisesRegex(ValueError,'duplicate'):c.inspect_catalog(catalog,policy)

    def test_policy_checks_symlink_parents_before_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog,policy=fixture(Path(tmp))
            with mock.patch.object(c,'plain',side_effect=ValueError('reparse_refused')):
                self.assertEqual(c.inspect_catalog(catalog,policy)['cases'][0]['status'],'blocked')


if __name__=='__main__':unittest.main()
