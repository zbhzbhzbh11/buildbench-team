"""Offline generation inheritance, with real durable budget stores only."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT))
from src.budget import Ledger, CaseBudget
from tools import threecase_evaluation_runtime as runtime
from tools.formal_case_validation import BuildMeter
from tools import threecase_generation_binding as binding

CASE_IDS = (
    'launchpad-focal-arm64-amd64-cysignals-efa90da21cf9',
    'launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0',
    'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f',
)
HISTORY = {'http': 94, 'known_tokens': 797917, 'cost_cny': '1.769378', 'full_builds': 12}
COMMIT = '572af2c9e216b8c53479d2d823f92e991368ceca'
PACKAGE_SHA = '301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2)+'\n', encoding='utf-8')


class GenerationBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ancestor = self.root / 'ancestor'
        self.old = self.ancestor / 'evidence'
        self.old.mkdir(parents=True)
        self.native = self.root / 'native'
        self.generation = self.root / 'generation'
        self.destination = self.generation / 'evidence'
        self.registry = self.old / 'model-registry.json'
        self.meter = self.old / 'build-meter.json'
        self.index = self.root / 'report/evidence-index.json'
        self.items = []
        for i, case_id in enumerate(CASE_IDS, 1):
            source = self.root / 'source' / str(i) / 'ledger.json'
            Ledger(source, 1, 12, {'deepseek': 12})
            workspace = self.native / 'cases' / str(i) / 'workspace'
            (workspace / 'work/repo/input').mkdir(parents=True)
            (workspace / 'work/repo/input/probe.txt').write_bytes(b'original\n')
            (workspace / 'input').mkdir()
            write(workspace / 'input/task.json', {'case_id': case_id})
            self.items.append({'index': i, 'case_id': case_id, 'workspace': str(workspace),
                'source_ledger_path': str(source), 'source_ledger_sha256': sha(source),
                'ledger_path': str(workspace / 'output/runtime-state/budget-ledger.json'),
                'case_budget_path': str(workspace / 'output/runtime-state/case-budget.json')})
        runtime.initialize_case_registry(self.registry, self.items, HISTORY)
        meter = BuildMeter(self.meter, max_build_calls=6)
        for case_id in CASE_IDS:
            attempt = meter.reserve('baseline', json.dumps({'case_id': case_id,
                'candidate_sha256': 'a'*64, 'environment_sha256': 'b'*64}))
            meter.start(attempt)
            meter.finish(attempt, 'build_failed', release=True)
        write(self.old / 'prepared.json', {'fixed': {'agent_commit': COMMIT,
            'agent_version': '0.4.12', 'package_sha256': PACKAGE_SHA},
            'cases': [{'case_id': c} for c in CASE_IDS], 'history': HISTORY,
            'original_build_prefix': json.loads(self.meter.read_text())['attempts']})
        write(self.ancestor / 'hard-stop.json', {
            'schema_version': 'formal-threecase-evaluation-hard-stop.1', 'stage': 'freeze',
            'production_host_defect': True, 'real_model_started': False, 'new_http': 0,
            'new_target_full_builds': 0, 'smoke': 'not_run', 'expansion_decision': 'blocked',
            'reason': 'freeze_contract_and_phase_receipt_filename_collision'})
        self.seal()

    def seal(self):
        files = {p.relative_to(self.ancestor).as_posix(): {'sha256': sha(p), 'bytes': p.stat().st_size}
                 for p in self.ancestor.rglob('*') if p.is_file()}
        write(self.index, {'root': str(self.ancestor), 'files': files, 'scope': 'offline fixture'})
        self.index_sha = sha(self.index)
        self.index_count = len(files)

    def invoke(self, destination=None, generation=None):
        with patch.multiple(binding, ANCESTOR_ROOT=self.ancestor, REPORT_INDEX=self.index,
                INDEX_SHA=self.index_sha, INDEX_FILE_COUNT=self.index_count, create=True):
            return binding.bind_generation(destination or self.destination, self.ancestor,
                generation_root=generation or self.generation, fixed_case_ids=CASE_IDS,
                history=HISTORY)

    def immutable_bytes(self):
        return {str(p): p.read_bytes() for p in self.ancestor.rglob('*') if p.is_file()}

    def test_inherits_exact_existing_bytes_paths_nonce_and_three_of_six_without_reseeding(self):
        before = self.immutable_bytes()
        canonical = {item['ledger_path']: Path(item['ledger_path']).read_bytes() for item in self.items}
        result = self.invoke()
        self.assertTrue((self.destination / 'model-registry.json').is_file(),
                        'fresh host must bind existing registry instead of creating new allowances')
        self.assertEqual((self.destination / 'model-registry.json').read_bytes(), self.registry.read_bytes())
        self.assertEqual((self.destination / 'build-meter.json').read_bytes(), self.meter.read_bytes())
        self.assertEqual(result['workspaces'], {str(i['index']): i['workspace'] for i in self.items})
        self.assertEqual(result['inherited_nonce'], json.loads(self.registry.read_text())['nonce'])
        owner = json.loads(Path(result['owner_path']).read_text())
        self.assertEqual(owner['generation_root'], str(self.generation))
        self.assertEqual(owner['registry_path'], str(self.destination / 'model-registry.json'))
        self.assertEqual(result['owner_sha256'], sha(result['owner_path']))
        self.assertEqual(self.immutable_bytes(), before)
        for path, expected in canonical.items():
            self.assertEqual(Path(path).read_bytes(), expected)
        self.assertFalse(any(Path(i['case_budget_path']).exists() for i in self.items))

    def test_same_generation_second_binding_is_rejected_and_bytes_are_unchanged(self):
        self.invoke(); before = self.immutable_bytes()
        with self.assertRaisesRegex(ValueError, 'already|owner|intent'):
            self.invoke()
        self.assertEqual(self.immutable_bytes(), before)

    def test_other_generation_cannot_claim_the_same_canonical_budgets(self):
        first = self.invoke(); owner_before = Path(first['owner_path']).read_bytes()
        next_root = self.root / 'another'
        with self.assertRaisesRegex(ValueError, 'owner|already'):
            self.invoke(next_root / 'evidence', next_root)
        self.assertEqual(Path(first['owner_path']).read_bytes(), owner_before)
        self.assertFalse((next_root / 'evidence/model-registry.json').exists())

    def test_missing_live_ledger_is_not_recreated(self):
        path = Path(self.items[0]['ledger_path']); path.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.invoke()
        self.assertFalse(path.exists())
        self.assertFalse((self.destination / 'model-registry.json').exists())

    def test_used_live_ledger_cannot_be_refunded_by_generation_copy(self):
        path = Path(self.items[0]['ledger_path'])
        ledger = Ledger(path, 1, 12, {'deepseek': 12})
        attempt = ledger.reserve('deepseek', 'case1', 40, 100, 2, 8, 'frozen estimate')
        ledger.settle(attempt, {'input_tokens': 20, 'output_tokens': 5})
        charged = path.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            self.invoke()
        self.assertEqual(path.read_bytes(), charged)
        self.assertFalse((self.destination / 'model-registry.json').exists())

    def test_case_deadline_store_existing_blocks_inheritance(self):
        path = Path(self.items[1]['case_budget_path'])
        CaseBudget(600, 80000, 12, state_path=path)
        before = path.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            self.invoke()
        self.assertEqual(path.read_bytes(), before)

    def test_production_attempt_marker_blocks_even_when_registry_is_not_started(self):
        marker = Path(self.items[2]['ledger_path']).parent / 'production-attempt.json'
        write(marker, {'nonce': 'interrupted-before-registry-update'})
        with self.assertRaisesRegex(ValueError, 'attempt|production'):
            self.invoke()
        self.assertTrue(marker.exists())

    def test_moved_workspace_is_rejected_without_moving_it_back(self):
        old = Path(self.items[0]['workspace']); moved = self.native / 'moved'
        shutil.move(str(old), str(moved))
        with self.assertRaises((ValueError, OSError)):
            self.invoke()
        self.assertTrue(moved.exists()); self.assertFalse(old.exists())

    def test_live_budget_cap_change_is_rejected_without_tightening_or_rewriting(self):
        path = Path(self.items[0]['ledger_path']); state = json.loads(path.read_text())
        state['limits']['max_attempts'] = 13; write(path, state)
        changed = path.read_bytes()
        with self.assertRaises((ValueError, OSError)):
            self.invoke()
        self.assertEqual(path.read_bytes(), changed)

    def test_running_build_slot_prevents_any_new_registry_or_meter(self):
        path = self.meter.with_name(self.meter.name+'.running'); write(path, {'attempt_id': 'uncertain'})
        with self.assertRaisesRegex(ValueError, 'running|uncertain'):
            self.invoke()
        self.assertTrue(path.exists()); self.assertFalse((self.destination / 'build-meter.json').exists())

    def test_registry_order_drift_is_rejected_even_with_an_independently_resealed_index(self):
        state = json.loads(self.registry.read_text())
        state['cases'][0], state['cases'][1] = state['cases'][1], state['cases'][0]
        write(self.registry, state); self.seal()
        with self.assertRaisesRegex(ValueError, 'order'):
            self.invoke()

    def test_ancestor_hash_change_is_rejected_before_claiming_ownership(self):
        (self.ancestor/'hard-stop.json').write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'index|evidence|hash|changed'):
            self.invoke()
        self.assertFalse((self.native/'evaluation-owner.json').exists())

    def test_ancestor_must_be_a_trustworthy_hard_stop_with_no_model_start(self):
        path = self.ancestor / 'hard-stop.json'; state = json.loads(path.read_text())
        state['real_model_started'] = True; write(path, state); self.seal()
        with self.assertRaisesRegex(ValueError, 'hard_stop|started'):
            self.invoke()
        self.assertFalse((self.native/'evaluation-owner.json').exists())

    def test_partial_copy_retains_intent_owner_and_prevents_same_or_new_generation_retry(self):
        original_copy = getattr(binding, '_copy_exact', None)
        if original_copy is None:
            self.fail('exclusive byte copy must preserve partial write on fault')
        def fail_meter(source, target):
            if Path(target).name == 'build-meter.json':
                Path(target).write_bytes(b'{partial')
                raise OSError('offline disk fault')
            return original_copy(source, target)
        before = self.immutable_bytes()
        with patch.object(binding, '_copy_exact', side_effect=fail_meter):
            with self.assertRaises(OSError): self.invoke()
        self.assertTrue((self.destination/'inheritance-intent.json').exists())
        self.assertTrue((self.native/'evaluation-owner.json').exists())
        self.assertEqual((self.destination/'build-meter.json').read_bytes(), b'{partial')
        with self.assertRaisesRegex(ValueError, 'owner|intent|already'): self.invoke()
        next_root = self.root / 'retry'
        with self.assertRaisesRegex(ValueError, 'owner|already'):
            self.invoke(next_root/'evidence', next_root)
        self.assertEqual(self.immutable_bytes(), before)

    def verify(self, result, generation=None, registry=None, meter=None):
        return binding.verify_binding(result, generation_root=generation or self.generation,
            registry_path=registry or self.destination/'model-registry.json',
            meter_path=meter or self.destination/'build-meter.json')

    def test_production_trust_anchors_resolve_inside_the_build_bench_workspace(self):
        self.assertEqual(binding.ANCESTOR_ROOT,
            ROOT.parent/'tmp/formal-threecase-eval-20261013-6bbfc5d0')
        self.assertEqual(binding.REPORT_INDEX,
            ROOT.parent/'测试结果/formal-threecase-evaluation-20261013-6bbfc5d0/evidence-index.json')

    def test_verify_returns_real_owner_without_changing_registry_meter_or_live_ledgers(self):
        result = self.invoke()
        paths = [self.destination/'model-registry.json', self.destination/'build-meter.json',
                 Path(result['owner_path']), *(Path(i['ledger_path']) for i in self.items)]
        before = {str(p): p.read_bytes() for p in paths}
        verified = self.verify(result)
        self.assertEqual(verified, json.loads(Path(result['owner_path']).read_text()))
        self.assertEqual({str(p): p.read_bytes() for p in paths}, before)

    def test_verify_rejects_other_generation_and_another_mutable_registry_location(self):
        result = self.invoke()
        with self.assertRaisesRegex(ValueError, 'generation|path|binding'):
            self.verify(result, generation=self.root/'other')
        copy = self.root / 'reseed.json'; shutil.copyfile(result['registry_path'], copy)
        with self.assertRaisesRegex(ValueError, 'registry|path|binding'):
            self.verify(result, registry=copy)

    def test_verify_rejects_changed_owner_even_when_json_remains_well_formed(self):
        result = self.invoke(); path = Path(result['owner_path']); owner = json.loads(path.read_text())
        owner['generation_root'] = str(self.root/'forged'); write(path, owner)
        with self.assertRaisesRegex(ValueError, 'owner'):
            self.verify(result)

    def test_verify_checks_new_registry_nonce_and_canonical_path_against_the_owner(self):
        result = self.invoke(); path = Path(result['registry_path']); state = json.loads(path.read_text())
        state['nonce'] = 'new-allowance-nonce'; write(path, state)
        with self.assertRaisesRegex(ValueError, 'nonce|registry|binding'):
            self.verify(result)

    def test_verify_allows_real_accounting_progress_without_pinning_zero_ledger_sha(self):
        result = self.invoke(); path = Path(self.items[0]['ledger_path'])
        ledger = Ledger(path, 1, 12, {'deepseek': 12})
        attempt = ledger.reserve('deepseek', 'case1', 40, 100, 2, 8, 'frozen estimate')
        ledger.settle(attempt, {'input_tokens': 20, 'output_tokens': 5})
        registry = Path(result['registry_path']); state = json.loads(registry.read_text())
        state['cases'][0].update(checkpoint_ledger_sha256=sha(path))
        write(registry, state)
        charged = path.read_bytes()
        self.assertEqual(self.verify(result)['inherited_nonce'], state['nonce'])
        self.assertEqual(path.read_bytes(), charged)

    def test_verify_meter_preserves_original_prefix_and_existing_candidate_consumption(self):
        result = self.invoke(); path = Path(result['meter_path'])
        meter = BuildMeter(path, max_build_calls=6)
        attempt = meter.reserve('candidate', json.dumps({'case_id': CASE_IDS[0]}))
        meter.start(attempt); meter.finish(attempt, 'build_failed', release=True)
        before = path.read_bytes()
        self.assertIsInstance(self.verify(result), dict)
        self.assertEqual(path.read_bytes(), before)
        state = json.loads(path.read_text()); state['attempts'][0]['id'] = 'refunded-original'
        write(path, state)
        with self.assertRaisesRegex(ValueError, 'meter|prefix|build'):
            self.verify(result)

    def test_verify_rejects_changed_source_binding_even_when_self_consistent_registry(self):
        result = self.invoke(); registry = Path(result['registry_path']); state = json.loads(registry.read_text())
        source = self.root/'other-zero-ledger.json'
        shutil.copyfile(state['cases'][0]['source_ledger_path'], source)
        state['cases'][0]['source_ledger_path'] = str(source); write(registry, state)
        with self.assertRaisesRegex(ValueError, 'source|registry|binding'):
            self.verify(result)

    def test_inherit_rejects_different_fixed_agent_and_build_cap_without_any_claim(self):
        prepared = self.old/'prepared.json'; state = json.loads(prepared.read_text())
        state['fixed']['agent_version'] = '0.4.13'; write(prepared, state); self.seal()
        with self.assertRaisesRegex(ValueError, 'agent'):
            self.invoke()
        self.assertFalse((self.native/'evaluation-owner.json').exists())

    def test_inherit_rejects_meter_cap_change_even_when_evidence_is_resealed(self):
        state = json.loads(self.meter.read_text()); state['max_build_calls'] = 7
        write(self.meter, state); self.seal()
        with self.assertRaisesRegex(ValueError, 'meter|six'):
            self.invoke()
        self.assertFalse((self.native/'evaluation-owner.json').exists())


if __name__ == '__main__':
    unittest.main()
