"""Local synthetic evidence only; no Agent, network or canonical ledger."""
import copy
import importlib
import importlib.util
import pathlib
import tempfile
import unittest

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


if __name__ == '__main__': unittest.main()
