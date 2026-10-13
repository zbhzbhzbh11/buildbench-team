"""Real resumed prepare/bind/guard with temporary production state.

Git/package identity, credentials and original target-image checks are isolated
fixtures. Filesystem inheritance, workspace comparison, budget stores and guard
binding are real. No phase wrapper, clock, HTTP, Docker or target build runs.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import sys
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import formal_threecase_evaluation as host
from tools import threecase_evaluation_runtime as runtime
from tools import threecase_evaluation_validation as validation
from tools import threecase_generation_binding as binding
from tools.tests import test_threecase_generation_binding as fixtures


class ResumePrepareIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.GenerationBindingTests(
            'test_inherits_exact_existing_bytes_paths_nonce_and_three_of_six_without_reseeding')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(sys, 'path', list(sys.path)))
        self.prior = f.root/'startup'
        self.shared_root = f.root/'shared-loop'
        self.evaluation_native = f.root/'new-native'
        self.environment = {'DEEPSEEK_API_KEY': 'temporary-offline-secret',
            'BB_AGENT_PROVIDER': 'deepseek', 'BB_AGENT_CODE_COMMIT': fixtures.COMMIT}
        self.package = f.root/'fixture-agent.zip'
        self.package_files = {'agent.yaml': b'version: 0.4.12\n',
                              'src/main.py': b'# immutable offline snapshot fixture\n'}
        with zipfile.ZipFile(self.package, 'w') as archive:
            for name, contents in self.package_files.items():
                archive.writestr(name, contents)
        self.package_map = {name: hashlib.sha256(contents).hexdigest()
                            for name, contents in self.package_files.items()}
        self._create_originals_and_contracts()
        self._create_existing_shared_accounting()
        f.seal()
        self.stack.enter_context(patch.multiple(binding, ANCESTOR_ROOT=f.ancestor,
            REPORT_INDEX=f.index, INDEX_SHA=f.index_sha, INDEX_FILE_COUNT=f.index_count))
        self.stack.enter_context(patch.multiple(host, AUTHORIZED_EXPERIMENT=f.generation,
            ANCESTOR_EXPERIMENT=f.ancestor, PRIOR=self.prior, OLD=self.shared_root,
            PACKAGE=self.package, INDEX_SHA=self.shared_index_sha))
        self.stack.enter_context(patch.object(host, 'fixed_identity', side_effect=self._fixed_identity))
        self.stack.enter_context(patch.object(host, 'runtime_env', return_value=self.environment))
        self.stack.enter_context(patch.object(host, 'git', return_value='c'*40))
        self.stack.enter_context(patch.object(host, 'prior_host', return_value=SimpleNamespace(
            verify_stable_environment=lambda: {'fixture_clock_environment': 'unchanged'})))
        self.stack.enter_context(patch.object(validation, 'check_original_material', return_value={'passed': True}))
        self.stack.enter_context(patch.object(validation, 'current_image', return_value={'image': {}}))
        self.evaluation = host.Evaluation(f.generation)
        self.evaluation.native = self.evaluation_native
        self.evaluation.agent = self.evaluation_native/'agent'
        self.old_bytes = f.immutable_bytes()
        self.live_bytes = {item['ledger_path']: Path(item['ledger_path']).read_bytes()
                           for item in f.items}
        self.shared_before = (self.shared_root/'shared-http-ledger.json').read_bytes()

    def _fixed_identity(self, snapshot=None):
        if snapshot is not None:
            host.verify_package(self.package, snapshot, self.package_map, fixtures.sha(self.package))
        return {'agent_commit': fixtures.COMMIT, 'agent_version': '0.4.12',
                'package_sha256': fixtures.PACKAGE_SHA, 'files': self.package_map}

    def _create_originals_and_contracts(self):
        f = self.fixture
        prepared = json.loads((f.old/'prepared.json').read_text())
        rows, controls, contracts, references, workspace_bindings = [], [], [], {}, {}
        smoke = f.root/'previous-success/evidence.json'
        fixtures.write(smoke, {'interface_passed': True, 'fixture': 'sealed previous probe'})
        references[str(smoke)] = fixtures.sha(smoke)
        for i, item in enumerate(f.items, 1):
            workspace = Path(item['workspace'])
            (workspace/'input/initial-build.log').write_bytes(b'initial target build failure only\n')
            original = f.root/'trusted-originals'/str(i)
            shutil.copytree(workspace/'input', original/'input')
            shutil.copytree(workspace/'work', original/'work')
            workspace_bindings[str(i)] = host.workspace_binding(workspace)
            row = {'index': i, 'case_id': item['case_id'], 'prepared': {'workspace': str(original)}}
            control = {'case_id': item['case_id'], 'result': {'image': {'config_id': 'fixture'}}}
            contract = {'passed': True, 'case_id': item['case_id'], 'code_commit': fixtures.COMMIT,
                'production_instruction': None, 'same_B_smoke': {
                    'package_sha256': fixtures.PACKAGE_SHA, 'evidence_sha256': {str(smoke): fixtures.sha(smoke)}}}
            contract_path = self.prior/'evidence/cases'/str(i)/'case-ready.json'
            fixtures.write(contract_path, contract)
            references[str(contract_path)] = fixtures.sha(contract_path)
            references[item['source_ledger_path']] = item['source_ledger_sha256']
            rows.append(row); controls.append(control); contracts.append(contract)
        _, _, validator = host.modules()
        prepared.update(cases=rows, controls=controls, contracts=contracts, references=references,
            production_workspace_bindings=workspace_bindings, build_configuration=validator.build_configuration())
        fixtures.write(f.old/'prepared.json', prepared)

    def _create_existing_shared_accounting(self):
        from src.budget import Ledger
        from tools.loop_budget import SharedLoopBudget, SmokeLedgerAdapter
        self.authority = {'loop_id': 'fixture-shared-loop', 'history_sha256': 'a'*64,
            'history_totals': {'http': 90, 'builds': 10, 'cost_cny': '1.692838'},
            'provider_identity': 'b'*64, 'pricing_basis': 'frozen conservative estimate'}
        fixtures.write(self.shared_root/'budget-identity.json', self.authority)
        shared = SharedLoopBudget(self.shared_root/'shared-http-ledger.json',
                                  create=True, **self.authority)
        local = Ledger(self.shared_root/'old-smoke-model-ledger.json', 3, 6, {'deepseek': 6})
        adapter = SmokeLedgerAdapter(shared, local, 'previous-successful-smoke')
        for input_tokens, output_tokens in ((8422, 286), (8422, 286), (8423, 286), (8423, 287)):
            ident = adapter.reserve('deepseek', 'smoke', 9000, 4096, 2, 8, self.authority['pricing_basis'])
            adapter.mark_sent(ident, body_sha256='c'*64, input_bytes=9000)
            adapter.settle(ident, {'input_tokens': input_tokens, 'output_tokens': output_tokens})
        # The shared store's four synthetic settled records represent inherited
        # usage only; no opener or Provider executes in this test.
        identity_path = self.shared_root/'budget-identity.json'
        index = {'files': {'budget-identity.json': {
            'sha256': fixtures.sha(identity_path), 'bytes': identity_path.stat().st_size}}}
        fixtures.write(self.shared_root/'evidence-index.json', index)
        self.shared_index_sha = fixtures.sha(self.shared_root/'evidence-index.json')

    def assert_accounting_unchanged(self):
        f = self.fixture
        self.assertEqual(f.immutable_bytes(), self.old_bytes)
        self.assertEqual((self.shared_root/'shared-http-ledger.json').read_bytes(), self.shared_before)
        for path, expected in self.live_bytes.items():
            self.assertEqual(Path(path).read_bytes(), expected)
        self.assertFalse(any(Path(item['case_budget_path']).exists() for item in f.items))
        self.assertFalse(any((Path(item['ledger_path']).parent/'production-attempt.json').exists()
                             for item in f.items))

    def prepare(self):
        with patch.object(runtime, 'initialize_case_registry',
                          side_effect=AssertionError('inheritance must not initialize a new registry')):
            return self.evaluation.prepare()

    def create_guard_contract(self):
        e = self.evaluation
        prepared = host.read(e.raw/'prepared.json')
        frozen = {'prepared_sha256': host.sha(e.raw/'prepared.json'), 'host_files': host.current_hosts(),
            'host_commit': 'c'*40, 'clock_stability': {'fixture_clock_environment': 'unchanged'},
            'credential_identity_sha256': hashlib.sha256(self.environment['DEEPSEEK_API_KEY'].encode()).hexdigest(),
            'build_configuration': prepared['build_configuration'], 'cases': prepared['cases']}
        host.save_new(e.raw/'freeze.json', frozen)
        host.save_new(e.raw/'freeze-seal.json', {'sha256': host.sha(e.raw/'freeze.json')})
        return frozen

    def test_prepare_inherits_canonical_paths_and_nonce_without_reseed_or_case_clone(self):
        result = self.prepare(); e = self.evaluation; f = self.fixture
        self.assertEqual(result, {'HTTP': 0, 'target_full_builds': 0, 'three_originals_inherited': True})
        self.assertEqual(e.registry.read_bytes(), f.registry.read_bytes())
        self.assertEqual((e.raw/'build-meter.json').read_bytes(), f.meter.read_bytes())
        self.assertFalse((e.native/'cases').exists())
        for i, item in enumerate(f.items, 1):
            self.assertEqual(e.case_workspace(i), Path(item['workspace']))
        self.assertEqual(host.file_map(e.agent), self.package_map)
        self.assertEqual((e.native/'smoke/work/repo/input/probe.txt').read_bytes(), b'before\n')
        task = host.read(e.native/'smoke/input/task.json')
        self.assertEqual(task['case_id'], 'synthetic-interface')
        prepared = e.prepared()
        self.assertTrue(prepared['smoke_inheritance']['requires_new_smoke'])
        self.assertEqual(prepared['smoke_inheritance']['new_smoke_limit_http'], 6)
        self.assertEqual(prepared['shared_before']['actual_http'], 4)
        self.assertAlmostEqual(prepared['shared_before']['cost_cny'], .076540)
        self.assertNotIn('DEEPSEEK_API_KEY', prepared['runtime_public_environment'])
        self.assertNotIn(self.environment['DEEPSEEK_API_KEY'], (e.raw/'prepared.json').read_text())
        self.assert_accounting_unchanged()

    def test_prepare_references_bind_immutable_sources_owner_and_receipt_but_not_live_counters(self):
        self.prepare(); e = self.evaluation; f = self.fixture
        prepared = e.prepared(); inherited = prepared['generation_inheritance']; references = prepared['references']
        self.assertEqual(references[str(f.index)], f.index_sha)
        self.assertEqual(references[inherited['owner_path']], inherited['owner_sha256'])
        self.assertEqual(references[str(e.raw/'inheritance.json')], inherited['inheritance_sha256'])
        for path in (e.registry, e.raw/'build-meter.json', self.shared_root/'shared-http-ledger.json',
                     *(Path(item['ledger_path']) for item in f.items)):
            self.assertNotIn(str(path), references)
        for path, digest in references.items():
            self.assertEqual(host.sha(path), digest)
        self.assert_accounting_unchanged()

    def test_real_guard_reads_owner_and_rejects_its_change_after_prepare(self):
        self.prepare(); frozen = self.create_guard_contract(); e = self.evaluation
        self.assertEqual(e.guard(), frozen)
        owner = Path(e.prepared()['generation_inheritance']['owner_path'])
        state = host.read(owner); state['registry_path'] = str(e.root/'other-ledger.json')
        owner.write_text(json.dumps(state), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'evidence_changed|owner|binding'):
            e.guard()
        self.assert_accounting_unchanged()

    def test_source_change_detected_after_handoff_leaves_claim_and_never_creates_new_case(self):
        path = Path(self.fixture.items[0]['workspace'])/'work/repo/input/probe.txt'
        path.write_bytes(b'external source edit\n')
        with self.assertRaisesRegex(ValueError, 'source_changed|source_differs'):
            self.prepare()
        self.assertTrue((self.fixture.native/'evaluation-owner.json').exists())
        self.assertTrue((self.evaluation.raw/'inheritance-intent.json').exists())
        self.assertFalse((self.evaluation.raw/'prepared.json').exists())
        self.assertFalse((self.evaluation.native/'cases').exists())
        self.assertEqual(path.read_bytes(), b'external source edit\n')
        self.assert_accounting_unchanged()

    def test_missing_canonical_ledger_stops_prepare_without_recreation_or_owner(self):
        ledger = Path(self.fixture.items[1]['ledger_path']); ledger.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.prepare()
        self.assertFalse(ledger.exists())
        self.assertFalse((self.fixture.native/'evaluation-owner.json').exists())
        self.assertFalse((self.evaluation.raw/'prepared.json').exists())
        self.assertFalse((self.evaluation.native/'cases').exists())
        self.assertEqual(self.fixture.immutable_bytes(), self.old_bytes)

    def test_changed_ready_contract_stops_before_canonical_ownership(self):
        contract = self.prior/'evidence/cases/2/case-ready.json'
        state = host.read(contract); state['production_instruction'] = 'unfair injected hint'
        contract.write_text(json.dumps(state), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'bound_evidence_changed|case_ready'):
            self.prepare()
        self.assertFalse((self.fixture.native/'evaluation-owner.json').exists())
        self.assertFalse((self.evaluation.raw/'prepared.json').exists())
        self.assert_accounting_unchanged()

    def test_second_prepare_cannot_restart_or_rebind_existing_canonical_allowances(self):
        self.prepare(); e = self.evaluation
        before = (e.raw/'prepared.json').read_bytes()
        owner = Path(e.prepared()['generation_inheritance']['owner_path']); owner_before = owner.read_bytes()
        with self.assertRaisesRegex(ValueError, 'fresh_native_root|already'):
            self.prepare()
        self.assertEqual((e.raw/'prepared.json').read_bytes(), before)
        self.assertEqual(owner.read_bytes(), owner_before)
        self.assert_accounting_unchanged()


if __name__ == '__main__':
    unittest.main()
