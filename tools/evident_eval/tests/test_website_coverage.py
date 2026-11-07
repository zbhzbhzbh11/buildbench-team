"""Free fixtures only: no model, builder, network, subprocess or live workspace."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.evident_eval import case_catalog as c
from tools.evident_eval import website_coverage as m


class CoverageArchiveTest(unittest.TestCase):
    def setUp(self):
        scratch = os.environ.get('BB_WEBSITE_COVERAGE_TEST_TMPDIR')
        if os.name == 'nt' and not scratch:
            scratch = 'D:/竞赛/build-bench/测试结果/runner200-upload-coverage-20261107/export-audit/test-scratch'
        if scratch:
            Path(scratch).mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.roots = [str(self.root)]
        for target in ('subprocess.run', 'subprocess.Popen', 'socket.create_connection'):
            guard = patch(target, side_effect=AssertionError('external execution forbidden'))
            guard.start(); self.addCleanup(guard.stop)
        self.binding = self.fixture()

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        return self.ref(path)

    @staticmethod
    def ref(path):
        return dict(path=str(path), bytes=path.stat().st_size, sha256=c.sha(path))

    def fixture(self):
        part = b'original attachment bytes'
        part_hash = hashlib.sha256(part).hexdigest()
        dsc = ('Format: 3.0 (quilt)\nSource: fixture\nVersion: 1-1\nChecksums-Sha256:\n '
               + part_hash + ' ' + str(len(part)) + ' fixture_1.orig.tar.gz\n').encode()
        original = self.root / 'original.tar'
        with tarfile.open(original, 'w') as archive:
            for name, data in [('fixture_1-1.dsc', dsc), ('fixture_1.orig.tar.gz', part)]:
                item = tarfile.TarInfo('input/' + name); item.size = len(data); item.mode = 0o644
                archive.addfile(item, io.BytesIO(data))
        meta = self.write('case.json', dict(case_id='fixture-case', package=dict(name='fixture', version='1-1')))
        original_ref = self.ref(original)
        config = dict(experiment_id='fixture-experiment', cases=[dict(case_id='fixture-case',
            original_sha256=original_ref['sha256'], input_materials=dict(source_archive=original_ref, case_metadata=meta))])
        freeze = self.write('freeze.json', dict(config=config))
        request = dict(experiment_id='fixture-experiment', case_id='fixture-case', task_id='fixture-task',
            freeze_sha256=freeze['sha256'], original_sha256=original_ref['sha256'], input_candidate_sha256=original_ref['sha256'], round=1, stage='agent')
        request_ref = self.write('request.json', request)
        result = dict(state='completed', binding=c.digest(request), task_id=request['task_id'],
            delivery_status='unchanged', exit_code=0, actual_Agent_executed=True,
            model_request_states=[dict(intent_id='request-1', status='settled')], candidate=None)
        source_tree = {'file': dict(kind='file', mode=0o644, bytes=1, sha256=hashlib.sha256(b'x').hexdigest())}
        preparation = dict(case_id=request['case_id'], task_id=request['task_id'], request_sha256=c.digest(request),
            source_archive_sha256=original_ref['sha256'], source_tree_sha256=c.digest(source_tree))
        prepared_ref = self.write('preparation.json', preparation)
        baseline_ref = self.write('baseline.json', dict(source=source_tree, preparation=preparation))
        exit_ref = self.write('process-exit.json', dict(task_id=request['task_id'], request_sha256=c.digest(request), exit_code=0, timed_out=False))
        snapshot = dict(schema='buildbench-terminal-source-tree-v1', case_id=request['case_id'], task_id=request['task_id'],
            request_sha256=c.digest(request), tree_sha256=c.digest(source_tree), source_tree=source_tree,
            baseline_sha256=baseline_ref['sha256'], preparation_sha256=prepared_ref['sha256'],
            process_exit_sha256=exit_ref['sha256'], observed_after_process_exit=True)
        return dict(case_id='fixture-case', freeze=freeze, request=request_ref, result=self.write('result.json', result),
            baseline=baseline_ref, preparation=prepared_ref, process_exit=exit_ref, terminal_tree=self.write('terminal-tree.json', snapshot),
            agent_result=self.write('agent-result.json', dict(status='completed', modified_paths=[])),
            run_report=self.write('run-report.json', dict(case=dict(case_id='fixture-case'), generation_state='no_change_unverified',
                termination=dict(kind='model_finished', code='finish', candidate_has_net_modifications=False))))

    def archive(self, kind='no_change_source_validation', binding=None, name='archive'):
        return m.archive_entry(kind, binding or self.binding, self.root/name, allowed_roots=self.roots)

    def contract(self, kind='no_change_source_validation', authority='offline_test_fixture'):
        return self.write('contract.json', dict(schema='buildbench-website-coverage-contract-v1', version='fixture-v1',
            suite_id='development-recommended-v1', authority=authority, entry_kinds={kind:'allowed'}))

    def change(self, key, update):
        value=c.read(self.binding[key]['path']); value.update(update)
        self.binding[key]=self.write(key+'-changed.json',value)

    def test_nochange_archives_exact_original_bytes_with_independent_kind(self):
        entry_ref=self.archive(); entry=c.read(entry_ref['path'])
        self.assertEqual(entry['kind'],'no_change_source_validation')
        self.assertFalse(entry['net_modified']);self.assertFalse(entry['repair_success'])
        self.assertEqual(entry['evidence_status'],'complete')
        self.assertEqual(entry['delivery']['source_origin'],'this_round_unchanged_input')
        dsc=Path(entry['delivery']['dsc'])
        with tarfile.open(self.root/'original.tar') as original:
            for item in original:
                self.assertEqual((dsc.parent/Path(item.name).name).read_bytes(),original.extractfile(item).read())
        self.assertEqual(self.archive(),entry_ref)
        (dsc.parent/'fixture_1.orig.tar.gz').write_bytes(b'tampered')
        with self.assertRaises(ValueError):self.archive()

    def test_pack_rechecks_entry_provenance_and_cannot_accept_relabelled_source(self):
        ref=self.archive();entry=c.read(ref['path'])
        entry['task_id']='another-task'
        forged=self.write('forged-entry.json',entry)
        with self.assertRaises(ValueError):
            m.contract_decision(forged,self.contract(),allowed_roots=self.roots)
        entry=c.read(ref['path']);dsc=Path(entry['delivery']['dsc'])
        dsc.write_bytes(dsc.read_bytes()+b'Changed: source bytes\n')
        entry['delivery'].update(dsc_sha256=c.sha(dsc),dsc_bytes=dsc.stat().st_size)
        forged=self.write('forged-source.json',entry)
        with self.assertRaises(ValueError):
            m.contract_decision(forged,self.contract(),allowed_roots=self.roots)

    def test_round_two_is_outside_this_r1_sidecar(self):
        request=c.read(self.binding['request']['path']);request['round']=2
        self.binding['request']=self.write('request.json',request)
        self.change('result',dict(binding=c.digest(request)))
        with self.assertRaisesRegex(ValueError,'request'):
            self.archive()

    def test_unknown_contract_never_packages_and_explicit_fixture_contract_does(self):
        ref=self.archive()
        self.assertEqual(m.contract_decision(ref,None,allowed_roots=self.roots)['status'],'pending_contract')
        with self.assertRaisesRegex(ValueError,'contract'):
            m.make_coverage_bundle([ref],self.root/'unknown',suite_id='development-recommended-v1',allowed_roots=self.roots)
        self.assertFalse((self.root/'unknown').exists())
        result=m.make_coverage_bundle([ref],self.root/'packed',suite_id='development-recommended-v1',
            contract_ref=self.contract(),allowed_roots=self.roots)
        with zipfile.ZipFile(result['bundle']['path']) as z:
            self.assertEqual(set(json.loads(z.read('manifest.json'))),{'schema_version','suite_id','cases'})
            self.assertEqual(set(json.loads(z.read('manifest.json'))['cases'][0]),{'case_id','worktree'})
        sidecar=c.read(result['sidecar']['path'])
        self.assertEqual(sidecar['entries'][0]['kind'],'no_change_source_validation')
        self.assertEqual(result,m.make_coverage_bundle([ref],self.root/'packed',suite_id='development-recommended-v1',
            contract_ref=self.contract(),allowed_roots=self.roots))
        with self.assertRaisesRegex(ValueError,'production'):
            m.make_coverage_bundle([ref],self.root/'production',suite_id='development-recommended-v1',
                contract_ref=self.contract(),allowed_roots=self.roots,production=True)

    def test_existing_bundle_cannot_be_replaced_with_sidecar_updated_together(self):
        entry=self.archive();contract=self.contract();target=self.root/'packed'
        result=m.make_coverage_bundle([entry],target,suite_id='development-recommended-v1',contract_ref=contract,allowed_roots=self.roots)
        bundle=Path(result['bundle']['path']);original_zip=bundle.read_bytes();original_sidecar=c.read(result['sidecar']['path'])
        bundle.write_bytes(b'not a zip despite matching sidecar')
        sidecar=c.read(result['sidecar']['path']);sidecar['bundle'].update(self.ref(bundle))
        Path(result['sidecar']['path']).write_text(json.dumps(sidecar),encoding='utf-8')
        with self.assertRaises(ValueError):
            m.make_coverage_bundle([entry],target,suite_id='development-recommended-v1',contract_ref=contract,allowed_roots=self.roots)
        bundle.write_bytes(original_zip)
        original_sidecar['entries'][0]['kind']='modified_candidate'
        Path(result['sidecar']['path']).write_text(json.dumps(original_sidecar),encoding='utf-8')
        with self.assertRaises(ValueError):
            m.make_coverage_bundle([entry],target,suite_id='development-recommended-v1',contract_ref=contract,allowed_roots=self.roots)

    def test_missing_snapshot_is_pending_evidence_and_cannot_pack(self):
        self.binding.pop('terminal_tree'); ref=self.archive();entry=c.read(ref['path'])
        self.assertEqual(entry['evidence_status'],'pending_evidence');self.assertNotIn('delivery',entry)
        with self.assertRaisesRegex(ValueError,'evidence'):
            m.make_coverage_bundle([ref],self.root/'packed',suite_id='development-recommended-v1',
                contract_ref=self.contract(),allowed_roots=self.roots)

    def test_errors_unknown_unsettled_and_wrong_case_cannot_become_nochange(self):
        for update in [dict(delivery_status='agent_error'),dict(state='unknown'),dict(exit_code=2),
                       dict(model_request_states=[dict(intent_id='x',status='unknown')])]:
            with self.subTest(update=update):
                binding=copy.deepcopy(self.binding);value=c.read(binding['result']['path']);value.update(update)
                binding['result']=self.write('bad-result.json',value)
                with self.assertRaises(ValueError):self.archive(binding=binding)
                self.assertFalse((self.root/'archive').exists())
        self.binding['case_id']='wrong-case'
        with self.assertRaises(ValueError):self.archive()

    def test_abnormal_control_retains_error_and_never_claims_agent_delivery(self):
        self.change('result',dict(delivery_status='agent_error',exit_code=2))
        ref=self.archive('abnormal_original_control');entry=c.read(ref['path'])
        self.assertEqual(entry['execution_fact']['delivery_status'],'agent_error')
        self.assertFalse(entry['agent_delivery']);self.assertFalse(entry['repair_success'])
        self.assertEqual(entry['delivery']['source_origin'],'original_input_control')
        self.assertEqual(m.contract_decision(ref,self.contract(),allowed_roots=self.roots)['status'],'pending_contract')

    def test_wrong_case_report_cannot_be_nochange_proof(self):
        self.change('run_report',dict(case=dict(case_id='another-case')))
        with self.assertRaisesRegex(ValueError,'case'):
            self.archive()

    def test_model_error_cannot_be_normal_nochange(self):
        self.change('run_report',dict(generation_state='agent_error',termination=dict(kind='model_error',code='error')))
        with self.assertRaises(ValueError):self.archive()

    def test_tree_proof_hash_binding_and_inventory_path_validation(self):
        for update in [dict(tree_sha256='0'*64),dict(case_id='wrong'),dict(observed_after_process_exit=False),
                       dict(baseline_sha256='0'*64),dict(source_tree={'../escape':dict(kind='file',mode=420,bytes=0,sha256='0'*64)})]:
            with self.subTest(update=update):
                binding=copy.deepcopy(self.binding);value=c.read(binding['terminal_tree']['path']);value.update(update)
                binding['terminal_tree']=self.write('bad-tree.json',value)
                with self.assertRaises(ValueError):self.archive(binding=binding)

    def test_wrong_reference_checksum_and_tar_links_traversal_are_rejected(self):
        bad=copy.deepcopy(self.binding);bad['freeze']['sha256']='0'*64
        with self.assertRaises(ValueError):self.archive(binding=bad)
        for name,kind in [('input/../escape','file'),('input/link','symlink')]:
            with self.subTest(name=name):
                self.binding=self.fixture()
                with tarfile.open(self.root/'original.tar','w') as archive:
                    item=tarfile.TarInfo(name)
                    if kind=='symlink':item.type=tarfile.SYMTYPE;item.linkname='/escape'
                    archive.addfile(item,io.BytesIO(b''))
                # Bind the hostile archive consistently, so archive inspection is the rejecting gate.
                freeze=c.read(self.binding['freeze']['path']);spec=freeze['config']['cases'][0]
                spec['input_materials']['source_archive']=self.ref(self.root/'original.tar')
                spec['original_sha256']=spec['input_materials']['source_archive']['sha256']
                self.binding['freeze']=self.write('freeze.json',freeze)
                request=c.read(self.binding['request']['path']);request.update(freeze_sha256=self.binding['freeze']['sha256'],original_sha256=spec['original_sha256'],input_candidate_sha256=spec['original_sha256'])
                self.binding['request']=self.write('request.json',request)
                self.change('result',dict(binding=c.digest(request),delivery_status='agent_error',exit_code=2))
                with self.assertRaises(ValueError):self.archive('abnormal_original_control')

    def test_original_supplement_is_preserved_but_not_published_as_DSC_attachment(self):
        self.change('result', dict(delivery_status='agent_error', exit_code=2))
        archive=self.root/'original.tar'
        with tarfile.open(archive,'a') as t:
            item=tarfile.TarInfo('input/historical.diff.gz');item.size=4;t.addfile(item,io.BytesIO(b'diff'))
        freeze=c.read(self.binding['freeze']['path']);spec=freeze['config']['cases'][0]
        spec['input_materials']['source_archive']=self.ref(archive);spec['original_sha256']=c.sha(archive)
        self.binding['freeze']=self.write('freeze.json',freeze)
        request=c.read(self.binding['request']['path']);request.update(freeze_sha256=self.binding['freeze']['sha256'],original_sha256=c.sha(archive),input_candidate_sha256=c.sha(archive))
        self.binding['request']=self.write('request.json',request);self.change('result',dict(binding=c.digest(request)))
        entry=c.read(self.archive('abnormal_original_control')['path'])
        self.assertEqual(entry['delivery']['additional_source_files'][0]['name'],'historical.diff.gz')
        self.assertNotIn('historical.diff.gz',[x['name'] for x in entry['delivery']['source_files']])

    def test_abnormal_missing_receipt_preserves_only_observed_execution_evidence(self):
        self.binding['result']=None
        self.binding['observed_status']='unknown'
        self.binding['execution_evidence']=[self.binding['process_exit']]
        ref=self.archive('abnormal_original_control');entry=c.read(ref['path'])
        self.assertFalse(entry['execution_fact']['receipt_present'])
        self.assertEqual(entry['execution_fact']['observed_status'],'unknown')
        self.assertFalse(entry['agent_delivery'])
        self.binding['execution_evidence']=[self.write('identityless.json',dict(message='not execution proof'))]
        identityless=c.read(self.archive('abnormal_original_control',name='identityless')['path'])
        self.assertEqual(identityless['evidence_status'],'pending_evidence')
        self.assertNotIn('delivery',identityless)
        self.binding.pop('execution_evidence')
        pending=c.read(self.archive('abnormal_original_control',name='pending')['path'])
        self.assertEqual(pending['evidence_status'],'pending_evidence');self.assertNotIn('delivery',pending)

    def test_modified_candidate_uses_bound_delivery_and_explicit_production_contract(self):
        folder=self.root/'candidate-parts';folder.mkdir()
        with tarfile.open(self.root/'original.tar') as t:
            for item in t:
                (folder/Path(item.name).name).write_bytes(t.extractfile(item).read())
        part=folder/'fixture_1.orig.tar.gz';dsc=folder/'fixture_1-1.dsc'
        result=c.read(self.binding['result']['path'])
        result.update(delivery_status='candidate_saved',candidate=dict(origin='this_experiment',net_modified=True,
            case_id='fixture-case',round=1,tree_sha256='a'*64,archive=self.ref(self.root/'original.tar'),
            delivery=dict(status='verified',source_origin='candidate',dsc=str(dsc),dsc_sha256=c.sha(dsc),
                source_files=[dict(name=part.name,bytes=part.stat().st_size,sha256=c.sha(part))])))
        self.binding['result']=self.write('modified-result.json',result)
        ref=self.archive('modified_candidate');entry=c.read(ref['path'])
        self.assertTrue(entry['net_modified']);self.assertTrue(entry['agent_delivery']);self.assertFalse(entry['repair_success'])
        bad=copy.deepcopy(self.binding);bad_result=copy.deepcopy(result);bad_result['exit_code']=1
        bad['result']=self.write('bad-exit-result.json',bad_result)
        with self.assertRaises(ValueError):self.archive('modified_candidate',binding=bad,name='bad-modified-exit')
        packed=m.make_coverage_bundle([ref],self.root/'modified-packed',suite_id='development-recommended-v1',
            contract_ref=self.contract('modified_candidate','official_platform_contract'),allowed_roots=self.roots,production=True)
        self.assertTrue(Path(packed['bundle']['path']).is_file())
        dsc.write_bytes(dsc.read_bytes().replace(b'3.0 (quilt)',b'3.0 (native)'))
        result['candidate']['delivery']['dsc_sha256']=c.sha(dsc)
        self.binding['result']=self.write('modified-result.json',result)
        with self.assertRaisesRegex(ValueError,'format'):
            self.archive('modified_candidate',name='wrong-format')

    def test_windows_colon_source_name_is_rejected_before_copying(self):
        with patch.object(m.os,'name','nt'):
            with self.assertRaisesRegex(ValueError,'Linux_required'):
                m._name('fixture_1:2.orig.tar.gz')

    @unittest.skipIf(os.name=='nt','native POSIX filename fixture')
    def test_native_colon_source_name_is_preserved(self):
        self.assertEqual(m._name('fixture_1:2.orig.tar.gz'),'fixture_1:2.orig.tar.gz')
        part=self.root/'fixture_1:2.orig.tar.gz';part.write_bytes(b'colon preserved')
        dsc=self.root/'fixture_1:2.dsc';dsc.write_bytes(b'DSC fixture')
        audit=dict(status='verified',dsc=str(dsc),dsc_sha256=c.sha(dsc),source_files=[dict(name=part.name,bytes=part.stat().st_size,sha256=c.sha(part))])
        output=self.root/'colon.zip'
        m.make_bundle([('fixture-case',audit)],output,portable_source_files=True)
        with zipfile.ZipFile(output) as z:
            self.assertEqual(z.read('cases/fixture-case/worktree/input/'+part.name),part.read_bytes())

    def test_terminal_links_cannot_escape_or_have_non_directory_ancestors(self):
        for tree in [{'link':dict(kind='symlink',mode=511,link='../escape')},
                     {'link':dict(kind='symlink',mode=511,link='C:/outside')},
                     {'d':dict(kind='symlink',mode=511,link='.'),'a':dict(kind='symlink',mode=511,link='d/../outside')},
                     {'link':dict(kind='symlink',mode=511,link='safe'),'link/file':dict(kind='file',mode=420,bytes=0,sha256='0'*64)}]:
            with self.subTest(tree=tree):
                with self.assertRaises(ValueError):m._tree_inventory(tree)

    def test_failure_before_atomic_publish_leaves_no_final_archive(self):
        with patch.object(m,'_publish',side_effect=OSError('fixture interruption')):
            with self.assertRaises(OSError):self.archive()
        self.assertFalse((self.root/'archive').exists())
        self.assertEqual(c.read(self.archive()['path'])['evidence_status'],'complete')


if __name__=='__main__':unittest.main()
