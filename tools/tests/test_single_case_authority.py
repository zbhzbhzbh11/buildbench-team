"""Free authorization tests against the hash-pinned, frozen old Authority.

Set SINGLE_CASE_BASE_MODULE if the frozen runtime is stored elsewhere. No
provider, credential loader, process launcher or production state is used.
"""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[2]
BASE_PATH = Path(os.environ.get('SINGLE_CASE_BASE_MODULE', str(
    ROOT.parent / 'old-route-net-cash-runtime-20261107/tools/old_route_authority.py')))
BASE_SHA = '98fc647b9d4310b0febd338dc0dcb00f705622f2ea833f153063e4983e40146b'
CASE = 'lp-noble-uhub-6d84782cad'
AUTHORITY_ID = 'evidence-release061-runner200-20261106'
INCREMENTAL_PERIOD = 'evidence-release061-runner200-20261106-incremental-v2'
RUNNER_OWNER = 'runner200'
RESERVE_CNY = Decimal('2.225152')


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_json(path):
    raw = Path(path).read_bytes()
    return raw, json.loads(raw)


def checked_reference(ref):
    path = Path(ref['path']).resolve()
    raw = path.read_bytes()
    if len(raw) != ref['bytes'] or sha(raw) != ref['sha256']:
        raise RuntimeError('fixture_reference_hash_changed')
    return path


def aware(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def money(value):
    return str(value)


def amount(value):
    return Decimal(value)


class Budget:
    """A read-only temporary evidence store for the real context verifier."""
    legacy_project_gate = False
    _fd = 1

    def __init__(self, root):
        self.root = root
        self.lock_path = root / 'authority.lock'
        self.release_ledger = root / 'release.json'
        self.identity = {'authorization_sha256': 'a' * 64}
        self.issued_at = datetime(2026, 11, 6, tzinfo=timezone.utc)
        self.clock = lambda: datetime(2026, 11, 10, tzinfo=timezone.utc)

    def _parallel_policy(self, ref, state):
        return deepcopy(self.lineage), deepcopy(self.sources)

    def _binding(self, fd):
        return {'device': 1, 'inode': 2}

    def _runner_totals(self, state):
        return Decimal(0), Decimal('6.675456')

    def _release_totals(self, state):
        return Decimal(0), Decimal(0), 'd' * 64, False


class SingleCaseAuthorityTests(unittest.TestCase):
    def setUp(self):
        # The first red run fails here, before any implementation exists.
        adapter_path = ROOT / 'tools/single_case_authority.py'
        self.assertTrue(adapter_path.exists(), 'single-case authorization adapter is missing')
        self.assertTrue(BASE_PATH.exists(), 'set SINGLE_CASE_BASE_MODULE to the frozen Authority source')
        self.assertEqual(sha(BASE_PATH.read_bytes()), BASE_SHA)
        self.base = self.load(BASE_PATH, '_single_case_frozen_authority')
        self.adapter = self.load(adapter_path, '_single_case_authority_under_test')
        self.Authority = self.adapter.make_authority_class(self.base)
        self.temp = tempfile.TemporaryDirectory(prefix='.single-case-authority-', dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.budget = Budget(self.root)
        self.now = self.budget.clock().isoformat()
        source = self.write('source.json', {})
        agent = self.write('frozen-061.zip', {'opaque_frozen_zip': True})
        period = self.write('period.json', dict(authority_id=AUTHORITY_ID, period_id=INCREMENTAL_PERIOD,
            authority_lock=str(self.budget.lock_path), successor_grant_sha256='b' * 64,
            account_identity_sha256='e' * 64))
        old_ids = ['old-%03d' % i for i in range(200)]
        old_config = dict(experiment_id='old200', model={'model': 'deepseek-flash'},
            cases=[dict(case_id=c, original_sha256='1' * 64) for c in old_ids],
            agent={'zip': agent}, budget={'experiment_id': 'old200', 'period_authorization': period})
        old_collection = self.write('old-collection.json', dict(fixed_case_ids=old_ids,
            fixed_denominator=200, single_dispatcher_lock=str(self.root / 'global.lock')))
        old_config_ref = self.write('old-config.json', old_config)
        old_freeze = self.write('old-freeze.json', dict(simulation=False, config=old_config))
        self.state = dict(handoff={'successor_authorization_sha256': 'b' * 64,
            'release_ledger_sha256': 'd' * 64}, legacy_opening={'unknown_reserved_cny': '38.901192'},
            runner_intents={}, old_route_groups={}, owner=RUNNER_OWNER,
            lock=self.budget._binding(1), **self.budget.identity)
        unknowns = []
        for i in range(3):
            request = dict(case_id=old_ids[i], task_id='task-%d' % i, experiment_id='historic')
            request_ref = self.write('old-request-%d.json' % i, request)
            row = dict(status='unknown', reserve_cny='2.225152', intent={'stage_sha256': sha(encoded(request))})
            key = str(i) * 64
            self.state['runner_intents'][key] = row
            terminal = self.write('old-terminal-%d.json' % i, dict(task_id=request['task_id'],
                request_sha256=sha(encoded(request))))
            unknowns.append(dict(intent_id=key, case_id=request['case_id'], task_id=request['task_id'],
                reservation_cny='2.225152', record_sha256=sha(encoded(row)), request_sha256=sha(encoded(request)),
                stage_request=request_ref, process_exit=terminal, closed_stage=terminal))
        amendment = self.write('cap200.json', {'effective_combined_cap_cny': '200'})
        self.state['budget_cap_amendment'] = {'authorization': amendment}
        lineage_ref = self.write('lineage.json', {})
        self.old = dict(schema='buildbench-old-route-group-authorization-v1', scope='new_fixed200_R1_same_authority',
            explicit_human_authorization=True, allow_new_group_repeat_R1=True, fixed_denominator=200,
            max_workers=4, agent_total_seconds=1200, group_id='old-group', experiment_id='old200',
            authority_id=AUTHORITY_ID, period_id=INCREMENTAL_PERIOD, authority_lock=str(self.budget.lock_path),
            successor_grant_sha256='b' * 64, native_authorization_sha256='a' * 64,
            account_identity_sha256='e' * 64, effective_combined_cap_cny='200', budget_amendment=amendment,
            legacy_opening_sha256=sha(encoded(self.state['legacy_opening'])), native_writer=self.ref(Path(__file__)),
            authority_module=self.ref(BASE_PATH), gateway_module=source, runner_module=source, code_review=source,
            authorization_evidence=source, read_lineage_ref=lineage_ref, config=old_config_ref, freeze=old_freeze,
            collection=old_collection, agent_zip=agent, model=old_config['model'], old_unknowns=unknowns,
            global_lock=str(self.root / 'global.lock'), old_writer_locks=['one', 'two', 'three'], issued_at=self.now,
            pricing=self.write('price.json', dict(model=old_config['model'], rates_cny_per_m=self.base.RATES,
                valid_until=(self.budget.clock() + timedelta(hours=1)).isoformat())))
        self.predecessor = self.write('predecessor.json', self.old)
        self.budget.lineage = {k: deepcopy(self.old[k]) for k in ('authority_id', 'period_id', 'authority_lock',
            'successor_grant_sha256', 'native_authorization_sha256', 'account_identity_sha256', 'model',
            'budget_amendment', 'collection', 'native_writer')}
        self.budget.lineage.update(freeze_set=[], agent_zip_sha256=agent['sha256'])
        self.budget.sources = {cid: (None, {'experiment_id': 'historic'}, {'original_sha256': '1' * 64}) for cid in old_ids}
        config = deepcopy(old_config)
        config.update(experiment_id='onecase', cases=[dict(case_id=CASE, original_sha256='2' * 64)])
        config['budget']['experiment_id'] = 'onecase'
        self.config = config
        self.group = deepcopy(self.old)
        self.group.update(schema='buildbench-single-case-group-authorization-v1', scope='single_case_R1_same_authority',
            allow_new_group_repeat_R1=False, fixed_denominator=1, max_workers=1, group_id='onecase-group',
            experiment_id='onecase', case_id=CASE, predecessor_group=self.predecessor,
            authority_base_module=self.old['authority_module'], gateway_base_module=self.old['gateway_module'],
            authority_module=self.ref(adapter_path), config=self.write('one-config.json', config),
            runner_module=self.write('one-controller.py', {'single_case_controller': True}),
            freeze=self.write('one-freeze.json', dict(simulation=False, config=config)),
            collection=self.write('one-collection.json', dict(fixed_denominator=1, fixed_case_ids=[CASE],
                single_dispatcher_lock=self.old['global_lock'])))
        self.evidence = dict(schema='buildbench-single-case-authorization-evidence-v1',
            scope='single_case_R1_same_authority', explicit_human_authorization=True,
            case_id=CASE, predecessor_group=self.predecessor, preserve_old_unknowns=True,
            preserve_legacy_holds=True, preserve_parallel_claims=True, source_thread_id='audit-extra-is-allowed')
        self.group['authorization_evidence'] = self.write('one-evidence.json', self.evidence)
        self.make_cash_opening()

    def load(self, path, name):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        self.addCleanup(sys.modules.pop, name, None)
        spec.loader.exec_module(module)
        return module

    def ref(self, path):
        path = Path(path).resolve()
        raw = path.read_bytes()
        return dict(path=str(path), bytes=len(raw), sha256=sha(raw))

    def write(self, name, value):
        path = self.root / name
        path.write_bytes(encoded(value))
        return self.ref(path)

    def make_cash_opening(self):
        self.budget.release_ledger.write_bytes(encoded({}))
        # The fixture's sealed release digest is derived from its actual bytes.
        self.state['handoff']['release_ledger_sha256'] = self.ref(self.budget.release_ledger)['sha256']
        snapshot = self.write('opening-native.json', self.state)
        index = self.write('opening-index.json', dict(schema='buildbench-old-route-cash-opening-settled-index-v1',
            snapshot_sha256=snapshot['sha256'], rows={}, runner_spent_cny='0'))
        balance = self.write('opening-balance.json', dict(source='authenticated_read_only_provider_api',
            currency='CNY', model=self.group['model'], account_identity_sha256='e' * 64,
            cash_cny='100', observed_at=self.now))
        fields = ('group_id', 'experiment_id', 'config', 'freeze', 'authority_id', 'period_id', 'authority_lock',
            'native_authorization_sha256', 'successor_grant_sha256', 'account_identity_sha256', 'model',
            'native_writer', 'authority_module', 'authorization_evidence')
        opening = {k: deepcopy(self.group[k]) for k in fields}
        opening.update(schema='buildbench-old-route-cash-opening-v1', scope='net_balance_opening_with_full_unresolved_holds',
            explicit_human_authorization=True, native_snapshot=snapshot, runner_settled_index=index,
            snapshot_observed_at=self.now, opening_balance=balance, opening_net_cash_cny='100',
            opening_runner_spent_cny='0', opening_release_spent_cny='0',
            release_ledger=self.ref(self.budget.release_ledger), issued_at=self.now)
        self.group['cash_opening'] = self.write('one-cash-opening.json', opening)

    def context(self):
        group_ref = self.write('one-group.json', self.group)
        authority = self.Authority(self.budget, group_ref, process_resolver=lambda pid=None: {})
        return authority._context(self.state)

    def install_full_agent_metadata(self, zip_changes=None):
        # This is the actual model-freeze-v1 shape: zip holds source metadata
        # in addition to its three-field file reference, and Agent also binds
        # its entrypoint, switches, version, source commit and smoke evidence.
        entrypoint = ['python', '-m', 'src.release_061']
        commit = 'c2b49f0f3b8a4a8695eed9dbc27dc64a862f978f'
        archive = dict(self.old['agent_zip'], commit=commit, entrypoint=entrypoint,
                       version='0.6.1+diag.1')
        archive.update(zip_changes or {})
        agent = dict(zip=archive, entrypoint=entrypoint, source_commit=commit,
            switches={'BB_AGENT_DECISION_EVIDENCE_SELECTION': '0',
                      'BB_AGENT_JOINT_DELIVERY_PROJECTION': '1'},
            version='0.6.1+diag.1', smoke=self.write('agent-smoke.json', {'passed': True}))
        prior_config = read_json(self.old['config']['path'])[1]
        prior_config['agent'] = deepcopy(agent)
        self.old['config'] = self.write('metadata-prior-config.json', prior_config)
        self.old['freeze'] = self.write('metadata-prior-freeze.json', dict(simulation=False, config=prior_config))
        self.predecessor = self.write('metadata-predecessor.json', self.old)
        self.group['predecessor_group'] = self.predecessor
        self.config['agent'] = deepcopy(agent)
        self.group['config'] = self.write('metadata-config.json', self.config)
        self.group['freeze'] = self.write('metadata-freeze.json', dict(simulation=False, config=self.config))
        self.evidence['predecessor_group'] = self.predecessor
        self.group['authorization_evidence'] = self.write('metadata-evidence.json', self.evidence)
        self.make_cash_opening()

    def test_full_original_agent_metadata_accepts_three_field_group_zip_ref(self):
        self.install_full_agent_metadata()
        before = deepcopy(self.state)
        group, config = self.context()
        self.assertEqual(set(group['agent_zip']), {'path', 'bytes', 'sha256'})
        self.assertEqual(config['agent']['zip']['version'], '0.6.1+diag.1')
        self.assertEqual(self.state, before)

    def test_agent_switch_change_is_rejected_even_with_identical_zip(self):
        config = deepcopy(self.config)
        config['agent']['switches'] = {'BB_AGENT_DECISION_EVIDENCE_SELECTION': '1'}
        self.group['config'] = self.write('changed-agent-config.json', config)
        self.group['freeze'] = self.write('changed-agent-freeze.json', dict(simulation=False, config=config))
        self.make_cash_opening()
        with self.assertRaisesRegex(RuntimeError, 'frozen_inputs_changed'):
            self.context()

    def test_agent_zip_path_and_bytes_must_match_original_group_projection(self):
        for changes in ({'path': str(self.root / 'different.zip')}, {'bytes': 1}):
            with self.subTest(changes=changes):
                self.install_full_agent_metadata(changes)
                with self.assertRaisesRegex(RuntimeError, 'frozen_inputs_changed'):
                    self.context()

    def test_valid_single_case_validates_predecessor_without_changing_state(self):
        before = deepcopy(self.state)
        group, config = self.context()
        self.assertEqual(config['cases'], [{'case_id': CASE, 'original_sha256': '2' * 64}])
        self.assertEqual(group['effective_combined_cap_cny'], '200')
        self.assertEqual(self.state, before)

    def test_factory_rejects_unreviewed_authority_source_before_context(self):
        changed = self.root / 'unreviewed-authority.py'
        changed.write_bytes(BASE_PATH.read_bytes() + b'\n# changed source\n')
        other = SimpleNamespace(__file__=str(changed), Authority=self.base.Authority, need=self.base.need)
        with self.assertRaises(ValueError):
            self.adapter.make_authority_class(other)

    def test_wrong_scope_case_repeat_and_capacity_are_rejected(self):
        for key, value in [('scope', 'new_fixed200_R1_same_authority'), ('case_id', 'other'),
                           ('allow_new_group_repeat_R1', True), ('max_workers', 4), ('fixed_denominator', 200)]:
            with self.subTest(key=key):
                before = deepcopy(self.group)
                self.group[key] = value
                with self.assertRaises(RuntimeError):
                    self.context()
                self.group = before

    def test_financial_lineage_and_original_locks_cannot_change(self):
        for key, value in [('effective_combined_cap_cny', '201'), ('period_id', 'new-period'),
                           ('read_lineage_ref', self.old['config']), ('global_lock', 'new-lock'),
                           ('old_writer_locks', []), ('agent_zip', self.old['config'])]:
            with self.subTest(key=key):
                before = deepcopy(self.group)
                self.group[key] = value
                with self.assertRaises(RuntimeError):
                    self.context()
                self.group = before

    def test_changed_unknown_record_is_rejected_by_real_predecessor(self):
        self.state['runner_intents']['0' * 64]['reserve_cny'] = '0'
        with self.assertRaisesRegex(RuntimeError, 'old_unknown_changed'):
            self.context()

    def test_dropped_unknown_from_new_group_is_rejected(self):
        self.group['old_unknowns'].pop()
        with self.assertRaises(RuntimeError):
            self.context()

    def test_changed_adapter_or_predecessor_source_hash_is_rejected(self):
        for key in ('authority_module', 'authority_base_module', 'predecessor_group', 'gateway_base_module', 'runner_module'):
            with self.subTest(key=key):
                before = deepcopy(self.group)
                self.group[key]['sha256'] = 'f' * 64
                with self.assertRaises(RuntimeError):
                    self.context()
                self.group = before

    def test_missing_preservation_authorization_is_rejected(self):
        self.evidence['preserve_parallel_claims'] = False
        self.group['authorization_evidence'] = self.write('bad-evidence.json', self.evidence)
        with self.assertRaises(RuntimeError):
            self.context()

    def test_material_freeze_and_period_must_match_exact_single_case(self):
        for mutate in ('case', 'period', 'model', 'zip'):
            with self.subTest(mutate=mutate):
                config = deepcopy(self.config)
                if mutate == 'case':
                    config['cases'].append(dict(case_id='extra', original_sha256='3' * 64))
                elif mutate == 'period':
                    config['budget']['period_authorization'] = self.old['config']
                elif mutate == 'model':
                    config['model'] = {'model': 'other'}
                else:
                    config['agent']['zip'] = self.old['config']
                previous = deepcopy(self.group)
                self.group['config'] = self.write('bad-config.json', config)
                self.group['freeze'] = self.write('bad-freeze.json', dict(simulation=False, config=config))
                with self.assertRaises(RuntimeError):
                    self.context()
                self.group = previous

    def test_unrecognized_group_field_cannot_expand_authorization(self):
        self.group['ignore_budget_halt'] = True
        with self.assertRaises(RuntimeError):
            self.context()

    def test_new_cash_opening_is_required_and_remains_hash_bound(self):
        old = self.group.pop('cash_opening')
        with self.assertRaises(RuntimeError):
            self.context()
        self.group['cash_opening'] = old
        Path(old['path']).write_bytes(b'{}')
        with self.assertRaises(RuntimeError):
            self.context()


if __name__ == '__main__':
    unittest.main()
