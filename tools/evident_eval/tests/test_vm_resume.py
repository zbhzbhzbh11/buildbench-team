"""Local synthetic evidence only; no Agent, network or canonical ledger."""
import copy
import importlib
import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_authority as authority, vm_bridge as bridge
from tools.evident_eval.tests.test_vm_freeze import write


class ResumeTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_resume'),
                             'a pinned no-replay continuation record is required')
        return importlib.import_module('tools.evident_eval.vm_resume')

    def fixture(self, root):
        m = self.module(); old = root/'old'; old.mkdir(); session = bridge.REMOTE+'/sessions/old'
        cfg = {'frozen': True, 'mode': 'development', 'agent_version': '0.1.12',
            'package_sha256': bridge.PACKAGE_SHA, 'case_ids': [bridge.DIGEST, bridge.CORE],
            'external_max_rounds': 3, 'max_build_attempts': 0, 'budget_cap_cny': 200,
            'ledger_path': str(authority.CANONICAL_LEDGER), 'vm_session_root': session,
            'vm_runner': {'routes': {'synthetic': 1}}, 'provider': {'model': 'deepseek-flash'},
            'vm_authority': {'account_identity_sha256': '1'*64, 'credential_identity_sha256': '2'*64},
            'agent_source_commit': 'a'*40, 'case_manifest_sha256': '3'*64,
            'source_archive_sha256': '4'*64, 'vm_original_trees': {bridge.DIGEST: '5'*64},
            'controlled_runtime': {'delivery_policy': 'after_delivery', 'agent_total_seconds': 1200,
                                   'feedback_factory': bridge.FACTORY}}
        cfg_sha = write(old/'run-config.json', cfg); write(old/'freeze.json', cfg)
        job = session+'/jobs/'+'a'*32; guest = job+'/workspace'
        request = {'schema': 'evident-vm-agent-request-v1', 'case_id': bridge.DIGEST, 'round': 1,
            'attempt_id': 'a'*32, 'config_sha256': cfg_sha,
            'config_binding_sha256': authority.bound_config_sha256(cfg), 'previous': {'rows': []},
            'broker': {'binding': {'case_id': bridge.DIGEST, 'round': 1}},
            'agent_package': {'sha256': bridge.PACKAGE_SHA}}
        request_path = old/'vm-agent/request.json'; request_sha = write(request_path, request)
        raw = {'schema': 'evident-vm-agent-receipt-v1',
            **{k: request[k] for k in ('case_id', 'round', 'attempt_id', 'config_sha256', 'config_binding_sha256')},
            'request_sha256': bridge.request_digest(request), 'binding': request['broker']['binding'],
            'vm_uuid': bridge.VM_UUID, 'engine_id': bridge.ENGINE, 'workspace': guest,
            'agent_process': {'exit_code': 0, 'cleanup_error': None},
            'final_probe': {'complete': True, 'processes': [], 'containers': []}, 'files': []}
        receipt_path = old/'vm-agent/download/receipt.json'; receipt_sha = write(receipt_path, raw)
        intent_path = old/'vm-agent/intent.json'
        intent_sha = write(intent_path, {'schema': 'evident-vm-agent-intent-v1', 'job': job,
            'request': {'path': str(request_path), 'sha256': request_sha},
            'identity': {'attempt_id': 'a'*32, 'case_id': bridge.DIGEST, 'round': 1,
                         'candidate_hash': bridge.request_digest(request)}})
        row = {'case_id': bridge.DIGEST, 'round': 1, 'status': 'delivered',
            'workspace': str(receipt_path.parent/'workspace'), 'vm_job': job, 'vm_guest_workspace': guest,
            'vm_request': {'path': str(request_path), 'sha256': request_sha},
            'vm_intent': {'path': str(intent_path), 'sha256': intent_sha},
            'vm_agent_evidence': {'path': str(receipt_path), 'sha256': receipt_sha},
            'delivery': {'roundtrip_inventory_sha256': '6'*64, 'dsc_sha256': '7'*64},
            'result': {'model_status': 'completed', 'stop_reason': 'model_finish',
                       'agent_delivery': {'status': 'verified'}}}
        write(old/'local-rounds.json', {'schema': 'evident-local-rounds-v1',
            'feedback_source': 'local_development', 'package_sha256': bridge.PACKAGE_SHA,
            'cases': {bridge.DIGEST: [row], bridge.CORE: []}})
        interruption = old/'environment-interruption'; interruption.mkdir()
        identity = {'case_id': bridge.DIGEST, 'round': 1, 'attempt_id': 'b'*32,
                    'candidate_hash': '6'*64}
        pre_request = {'schema': 'evident-vm-request-v1', **identity,
                       'expected_vm_uuid': bridge.VM_UUID, 'expected_engine_id': bridge.ENGINE}
        pre_request_sha = write(interruption/'request.json', pre_request)
        write(interruption/'request-frozen.json', pre_request)
        (interruption/'worker.py').write_bytes(b'# synthetic worker\n')
        files = [{'path': p.name, 'bytes': p.stat().st_size, 'sha256': m.sha(p)}
                 for p in (interruption/'request.json', interruption/'request-frozen.json', interruption/'worker.py')]
        pre_receipt = {'schema': 'evident-vm-receipt-v1', **identity,
            'request_sha256': pre_request_sha, 'status': 'environment_failure', 'phase': 'unknown',
            'actionable': False, 'input_verified': False, 'immutable_case_verified': False,
            'artifacts': [], 'returncode': None, 'check_returncode': None,
            'check_exit_code': None, 'build_exit_code': None, 'files': files}
        pre_path = interruption/'raw-precheck-receipt.json'; pre_sha = write(pre_path, pre_receipt)
        completed = {'identity': identity, 'terminal_evidence': {'path': str(pre_path), 'sha256': pre_sha,
            'schema': pre_receipt['schema'], 'status': 'precheck_refused_no_execution',
            'returncode': None, 'request_sha256': pre_request_sha},
            'probe': {'identity': identity, 'source': 'host_transport', 'complete': True,
                'processes': [], 'containers': [], 'vm_uuid': bridge.VM_UUID, 'engine_id': bridge.ENGINE,
                'case_exists': False, 'output_exists': False, 'request_sha256': pre_request_sha,
                'receipt_sha256': pre_sha, 'job_files': [f['path'] for f in files]+['receipt.json']},
            'Agent_restarted': False, 'Case_check_started': False, 'Case_build_started': False}
        recovery = interruption/'recovered.json'
        write(recovery, {'schema': 'evident-vm-precheck-recovery-v1', 'completed': completed})
        manifest_path = root/'resume.json'; manifest = m.build_manifest(old, recovery)
        write(manifest_path, manifest)
        return m, old, cfg, row, recovery, manifest_path

    def test_lineage_binds_old_round_and_allows_only_same_guest_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            m, old, cfg, row, recovery, path = self.fixture(pathlib.Path(tmp))
            new = copy.deepcopy(cfg); new['vm_session_root'] = bridge.REMOTE+'/sessions/new'
            new['vm_resume'] = m.binding(path)
            manifest = m.validate_manifest(path, new_config=new)
            self.assertEqual(manifest['rounds_consumed'], {bridge.DIGEST: 1, bridge.CORE: 0})
            inherited = copy.deepcopy(row); inherited['workspace'] = str(path.parent/'new/download/workspace')
            inherited['vm_agent_evidence']['path'] = str(path.parent/'new/download/receipt.json')
            imported_receipt = pathlib.Path(inherited['vm_agent_evidence']['path'])
            imported_receipt.parent.mkdir(parents=True)
            imported_receipt.write_bytes(pathlib.Path(row['vm_agent_evidence']['path']).read_bytes())
            inherited['imported_agent_from'] = new['vm_resume']
            self.assertEqual(m.authorized_source(new, inherited), cfg['vm_session_root'])
            self.assertIsNone(m.authorized_source(new, {'vm_guest_workspace': new['vm_session_root']+'/jobs/c/workspace'}))
            inherited['vm_guest_workspace'] += '-different'
            with self.assertRaisesRegex(ValueError, 'lineage'):
                m.authorized_source(new, inherited)
            inherited['vm_guest_workspace'] = row['vm_guest_workspace']
            imported_receipt.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed|receipt'):
                m.authorized_source(new, inherited)

    def test_changed_old_book_or_increased_round_budget_cannot_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            m, old, cfg, row, recovery, path = self.fixture(pathlib.Path(tmp))
            new = copy.deepcopy(cfg); new['vm_session_root'] = bridge.REMOTE+'/sessions/new'
            new['external_max_rounds'] = 4
            with self.assertRaisesRegex(ValueError, 'contract'):
                m.validate_manifest(path, new_config=new)
            write(old/'local-rounds.json', {})
            with self.assertRaisesRegex(ValueError, 'changed'):
                m.validate_manifest(path)

    def test_raw_build_started_or_recovery_claim_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            m, old, cfg, row, recovery, path = self.fixture(pathlib.Path(tmp))
            value = m.platform.read(recovery)
            value['completed']['Case_check_started'] = True; write(recovery, value)
            with self.assertRaisesRegex(ValueError, 'precheck'):
                m.build_manifest(old, recovery)

    def completed_fixture(self, root):
        m, old, cfg, row, recovery, v1_path = self.fixture(root)
        completed = root/'completed'; completed.mkdir()
        source_cfg = copy.deepcopy(cfg)
        source_cfg['vm_session_root'] = bridge.REMOTE+'/sessions/completed'
        source_cfg['vm_resume'] = m.binding(v1_path)
        cfg_sha = write(completed/'run-config.json', source_cfg)
        write(completed/'freeze.json', source_cfg)
        digest = copy.deepcopy(row); digest.update(status='succeeded', original_hash='5'*64,
            round_start_hash='5'*64, quality={'status': 'clean', 'net_modified': True},
            validation={'status': 'success', 'phase': 'build', 'actionable': False},
            imported_agent_from=source_cfg['vm_resume'])
        core = copy.deepcopy(row); core.update(case_id=bridge.CORE, status='unchanged',
            original_hash=m.CORE_ORIGINAL_TREE, round_start_hash=m.CORE_ORIGINAL_TREE,
            quality={'status': 'clean', 'net_modified': False},
            reason='original_candidate_reuses_prior_calibration_no_build')
        core['delivery'].update(roundtrip_inventory_sha256=m.CORE_ORIGINAL_TREE, dsc_sha256='9'*64)
        req = copy.deepcopy(m.platform.read(row['vm_request']['path']))
        req.update(case_id=bridge.CORE, attempt_id='c'*32, config_sha256=cfg_sha,
                   config_binding_sha256=authority.bound_config_sha256(source_cfg))
        req['broker']['binding'] = {'case_id': bridge.CORE, 'round': 1}
        core_req = completed/'core/request.json'; core_req_sha = write(core_req, req)
        core_job = source_cfg['vm_session_root']+'/jobs/'+'c'*32
        raw = copy.deepcopy(m.platform.read(row['vm_agent_evidence']['path']))
        raw.update(**{k:req[k] for k in ('case_id','attempt_id','config_sha256','config_binding_sha256')},
            request_sha256=bridge.request_digest(req), binding=req['broker']['binding'],
            workspace=core_job+'/workspace')
        core_receipt = completed/'core/download/receipt.json'; core_receipt_sha = write(core_receipt, raw)
        core_intent = completed/'core/intent.json'
        core_intent_sha = write(core_intent, {'schema':'evident-vm-agent-intent-v1', 'job':core_job,
            'request':{'path':str(core_req),'sha256':core_req_sha},
            'identity':{'case_id':bridge.CORE,'round':1,'attempt_id':'c'*32,'candidate_hash':bridge.request_digest(req)}})
        core.update(vm_job=core_job, vm_guest_workspace=core_job+'/workspace',
            workspace=str(core_receipt.parent/'workspace'),
            vm_request={'path':str(core_req),'sha256':core_req_sha},
            vm_intent={'path':str(core_intent),'sha256':core_intent_sha},
            vm_agent_evidence={'path':str(core_receipt),'sha256':core_receipt_sha})
        write(completed/'local-rounds.json', {'schema':'evident-local-rounds-v1',
            'feedback_source':'local_development','package_sha256':bridge.PACKAGE_SHA,
            'cases':{bridge.DIGEST:[digest],bridge.CORE:[core]}})
        archive_path = root/'historical.json'; archive_sha = write(archive_path, {'synthetic':'original negative'})
        archive = {'schema':'evident-archived-core-negative-binding-v1',
            'validator':'archived-native-original-negative-v1','manifest_path':str(archive_path),
            'manifest_sha256':archive_sha,'case_id':bridge.CORE,'round':1,
            'source_tree_sha256':m.CORE_ORIGINAL_TREE,'delivered_dsc_sha256':'9'*64,
            'original_dsc_sha256':m.CORE_ORIGINAL_DSC,'historical_reuse':True}
        return m, completed, source_cfg, digest, core, archive

    def test_completed_v2_preserves_both_rounds_and_two_original_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            m, source, cfg, digest_row, core, archive = self.completed_fixture(pathlib.Path(tmp))
            with patch.object(m, '_verified_completed_workspace', return_value=[]), \
                    patch.object(m, '_archive_validate_binding', return_value={}):
                manifest = m.build_completed_manifest(source, archive)
                path = pathlib.Path(tmp)/'v2.json'; write(path, manifest)
                new = copy.deepcopy(cfg); new['vm_session_root'] = bridge.REMOTE+'/sessions/new-v2'
                new['archived_core_negative'] = archive; new['vm_resume'] = m.binding(path, new_config=new)
                self.assertEqual(new['vm_resume']['rounds_consumed'], {bridge.DIGEST:1,bridge.CORE:1})
                self.assertEqual(manifest['completed_cases'], [bridge.DIGEST])
                self.assertFalse(manifest['historical_DSC_equals_delivered_DSC'])
                for old in (digest_row, core):
                    row = copy.deepcopy(old); row['imported_agent_from'] = new['vm_resume']
                    self.assertEqual(m.authorized_source(new,row), old['vm_job'].rsplit('/jobs/',1)[0])
                changed = copy.deepcopy(digest_row); changed.update(status='delivered', imported_agent_from=new['vm_resume'])
                with self.assertRaisesRegex(ValueError,'Digest|completed|stop'):
                    m.authorized_source(new,changed)
                changed = copy.deepcopy(core); changed.update(status='delivered', imported_agent_from=new['vm_resume'])
                with self.assertRaisesRegex(ValueError,'feedback|archive'):
                    m.authorized_source(new,changed)
                changed['validation']={'validator':m.ARCHIVE_VALIDATOR,'status':'build_failed','phase':'build',
                    'actionable':True,'historical_reuse':True,'performed_after_current_Agent_exit':False,
                    'independent_acceptance_after_agent_exit':False}
                with patch.object(m,'_archive_validate_feedback',return_value={}):
                    self.assertEqual(m.authorized_source(new,changed),cfg['vm_session_root'])

    def test_completed_v2_requires_exact_archive_and_unchanged_old_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            m, source, cfg, digest_row, core, archive = self.completed_fixture(pathlib.Path(tmp))
            with patch.object(m,'_verified_completed_workspace',return_value=[]), \
                    patch.object(m,'_archive_validate_binding',return_value={}):
                bad=copy.deepcopy(archive);bad['delivered_dsc_sha256']=m.CORE_ORIGINAL_DSC
                with self.assertRaisesRegex(ValueError,'archive'):
                    m.build_completed_manifest(source,bad)
                manifest=m.build_completed_manifest(source,archive);path=pathlib.Path(tmp)/'v2.json';write(path,manifest)
                new=copy.deepcopy(cfg);new['vm_session_root']=bridge.REMOTE+'/sessions/new-v2'
                with self.assertRaisesRegex(ValueError,'archive'):
                    m.validate_manifest(path,new_config=new)
                write(source/'local-rounds.json',{})
                with self.assertRaisesRegex(ValueError,'changed'):
                    m.validate_manifest(path)


if __name__ == '__main__': unittest.main()
