"""Synthetic host authority tests; never touch the shared production ledger."""
import concurrent.futures
import copy
import datetime
import hashlib
import importlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


IDENTITY = {'attempt_id': 'a' * 32, 'case_id': 'synthetic-case', 'round': 1,
            'candidate_hash': 'c' * 64}


def write(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')
    return hashlib.sha256(path.read_bytes()).hexdigest()


class HostAuthorityTests(unittest.TestCase):
    def authority(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_authority'),
                             'host serial and ledger authority must be implemented')
        return importlib.import_module('tools.evident_eval.vm_authority')

    def terminal(self, root, identity=IDENTITY):
        path = root / 'terminal.json'
        write(path, {'schema': 'evident-vm-receipt-v1', **identity,
                     'status': 'passed', 'returncode': 0})
        return path

    def probe(self, module, identity=IDENTITY, **changes):
        values = {'identity': identity, 'processes': (), 'containers': (),
                  'complete': True, 'source': 'host_transport'}
        values.update(changes)
        return lambda actual: module.HostProbe(**values)

    def fixture(self, module, root):
        """Create only synthetic, non-secret authenticated-response fixtures."""
        now = datetime.datetime.now(datetime.timezone.utc)
        stamp = now.isoformat()
        ledger = root / 'synthetic-ledger.json'
        prefix = [{'id': 'historical-' + str(i), 'status': 'unsettled',
                   'reservation_cny': 0.1} for i in range(76)]
        # Substitute only the known historical digest, never a configurable
        # production bypass. All tests still use the real canonical-path gate.
        prefix_sha = hashlib.sha256(json.dumps(prefix, sort_keys=True,
            separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        for name, value in (('HISTORICAL_PREFIX_COUNT', 76), ('HISTORICAL_PREFIX_SHA256', prefix_sha)):
            replacement = patch.object(module, name, value, create=True)
            replacement.start(); self.addCleanup(replacement.stop)
        write(ledger, {'schema': 'evident.budget.v1', 'limit_cny': 200,
                       'records': prefix})
        balance = root / 'balance.json'
        models = root / 'models.json'
        balance_sha = write(balance, {'is_available': True, 'balance_infos': [
            {'currency': 'CNY', 'total_balance': '100'}]})
        models_sha = write(models, {'object': 'list', 'data': [
            {'id': 'synthetic-model', 'object': 'model'}]})
        provider = {'name': 'synthetic', 'model': 'synthetic-model',
                    'endpoint': 'https://synthetic.invalid/responses', 'protocol': 'responses'}
        evidence = root / 'account.json'
        evidence_sha = write(evidence, {'schema': 'evident-account-model-balance-v1',
            'source': 'authenticated_read_only_provider_api', 'observed_at': stamp,
            'account_identity_sha256': '1' * 64, 'credential_identity_sha256': '2' * 64,
            'provider': provider, 'balance_cny': '100', 'model_id': 'synthetic-model',
            'responses': [
                {'kind': 'balance', 'path': str(balance), 'sha256': balance_sha,
                    'status': 200, 'redirects': 0, 'retries': 0,
                    'method': 'GET', 'url': 'https://synthetic.invalid/user/balance'},
                {'kind': 'models', 'path': str(models), 'sha256': models_sha,
                 'status': 200, 'redirects': 0, 'retries': 0,
                 'method': 'GET', 'url': 'https://synthetic.invalid/models'}]})
        frozen = root / 'refreeze.json'
        config = {'code_commit': 'f' * 40, 'ledger_path': str(ledger),
            'provider': provider, 'vm_runner': {'paid_enabled': True},
            'vm_authority': {'schema': 'evident-host-authority-v1',
                'refreeze_path': str(frozen), 'refreeze_sha256': '',
                'account_evidence_path': str(evidence),
                'account_evidence_sha256': evidence_sha,
                'account_identity_sha256': '1' * 64, 'credential_identity_sha256': '2' * 64}}
        freeze = {'schema': 'evident-vm-paid-freeze-v1', 'paid_enabled': True,
            'scope': 'new-paid-vm-experiment',
            'supersedes': 'evident-core-digest-vm-3round-20261024T151824Z',
            'frozen_at': stamp, 'runner_git_sha': 'f' * 40,
            'config_sha256': module.bound_config_sha256(config),
            'shared_ledger': str(ledger), 'limit_cny': 200,
            'ledger_records_prefix': prefix, 'historical_unknown_count': 76,
            'account_evidence_sha256': evidence_sha,
            'account_identity_sha256': '1' * 64, 'credential_identity_sha256': '2' * 64}
        config['vm_authority']['refreeze_sha256'] = write(frozen, freeze)
        return config, ledger, prefix

    def test_free_lock_does_not_clear_an_unfinished_claim(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); guard = m.HostSerialGuard(root/'serial.lock', root/'serial.json')
            with guard.claim(IDENTITY):
                pass
            with self.assertRaisesRegex(ValueError, 'active'):
                with guard.claim(IDENTITY): pass
            changed = {**IDENTITY, 'attempt_id': 'b' * 32}
            with self.assertRaisesRegex(ValueError, 'active'):
                with guard.claim(changed): pass

    def test_crash_leaves_claim_after_os_lock_is_released(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            code = ('import os,pathlib,sys; from tools.evident_eval.vm_authority import HostSerialGuard; '
                    'p=pathlib.Path(sys.argv[1]); '
                    'g=HostSerialGuard(p/"serial.lock",p/"serial.json"); '
                    'lease=g.claim(' + repr(IDENTITY) + '); lease.__enter__(); os._exit(17)')
            result = subprocess.run([sys.executable, '-c', code, str(root)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 17, result.stderr)
            guard = m.HostSerialGuard(root/'serial.lock', root/'serial.json')
            with self.assertRaisesRegex(ValueError, 'active'):
                with guard.claim(IDENTITY): pass

    def test_live_os_lock_blocks_second_process(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            code = ('import pathlib,sys; from tools.evident_eval.vm_authority import HostSerialGuard; '
                    'p=pathlib.Path(sys.argv[1]); '
                    'g=HostSerialGuard(p/"serial.lock",p/"serial.json"); '
                    'lease=g.claim(' + repr(IDENTITY) + '); lease.__enter__(); '
                    'print("claimed",flush=True); sys.stdin.readline()')
            child = subprocess.Popen([sys.executable, '-c', code, str(root)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'claimed')
                with self.assertRaisesRegex(ValueError, 'writer_active'):
                    with m.HostSerialGuard(root/'serial.lock', root/'serial.json').claim(IDENTITY): pass
            finally:
                child.communicate('\n', timeout=10)
            self.assertEqual(child.returncode, 0)

    def test_recovery_requires_matching_identity_trusted_live_probe_and_terminal(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); guard = m.HostSerialGuard(root/'serial.lock', root/'serial.json')
            with guard.claim(IDENTITY): pass
            terminal = self.terminal(root)
            bad_identity = {**IDENTITY, 'round': 2}
            with self.assertRaisesRegex(ValueError, 'identity'):
                guard.recover(bad_identity, probe=self.probe(m, bad_identity), terminal_evidence=terminal)
            for probe in (None, {}, self.probe(m, complete=False),
                          self.probe(m, processes=({'pid': 123},)),
                          self.probe(m, containers=('still-running',)),
                          self.probe(m, source='receipt'), self.probe(m, bad_identity)):
                with self.subTest(probe=probe), self.assertRaises(ValueError):
                    guard.recover(IDENTITY, probe=probe, terminal_evidence=terminal)
            with self.assertRaises(ValueError):
                guard.recover(IDENTITY, probe=self.probe(m), terminal_evidence=root/'missing')
            wrong = self.terminal(root, bad_identity)
            with self.assertRaisesRegex(ValueError, 'terminal'):
                guard.recover(IDENTITY, probe=self.probe(m), terminal_evidence=wrong)
            terminal = self.terminal(root)
            result = guard.recover(IDENTITY, probe=self.probe(m), terminal_evidence=terminal)
            self.assertEqual(result['status'], 'passed')
            self.assertIsNone(json.loads((root/'serial.json').read_text())['active'])
            with self.assertRaisesRegex(ValueError, 'already_terminal'):
                with guard.claim(IDENTITY): pass

    def test_complete_requires_observed_quiescence_and_preserves_terminal_history(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); guard = m.HostSerialGuard(root/'serial.lock', root/'serial.json')
            with guard.claim(IDENTITY) as lease:
                with self.assertRaises(ValueError):
                    lease.complete(probe=self.probe(m, containers=('live',)),
                                   terminal_evidence=self.terminal(root))
                lease.complete(probe=self.probe(m), terminal_evidence=self.terminal(root))
            next_id = {**IDENTITY, 'attempt_id': 'b' * 32, 'round': 2}
            with guard.claim(next_id): pass
            state = json.loads((root/'serial.json').read_text())
            self.assertEqual(state['completed'][0]['identity'], IDENTITY)
            self.assertEqual(state['active']['identity'], next_id)

    def test_recovery_after_completed_claim_verifies_same_terminal_idempotently(self):
        m=self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp); guard=m.HostSerialGuard(root/'serial.lock',root/'serial.json')
            receipt=self.terminal(root)
            with guard.claim(IDENTITY) as lease:
                lease.complete(probe=self.probe(m),terminal_evidence=receipt)
            guard.recover(IDENTITY,probe=self.probe(m),terminal_evidence=receipt)
            state=json.loads((root/'serial.json').read_text(encoding='utf-8'))
            self.assertEqual(len(state['completed']),1)
            write(receipt,{'schema':'evident-vm-receipt-v1',**IDENTITY,'status':'build_failed','returncode':1})
            with self.assertRaises(ValueError):
                guard.recover(IDENTITY,probe=self.probe(m),terminal_evidence=receipt)

    def test_corrupt_serial_state_fails_closed_without_overwrite(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); state = root/'serial.json'; state.write_text('{broken')
            with self.assertRaisesRegex(ValueError, 'state'):
                with m.HostSerialGuard(root/'serial.lock', state).claim(IDENTITY): pass
            self.assertEqual(state.read_text(), '{broken')

    def test_terminal_replaced_during_live_probe_cannot_clear_claim(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); guard = m.HostSerialGuard(root/'serial.lock', root/'serial.json')
            terminal = self.terminal(root)
            def replaced(identity):
                write(terminal, {'status': 'unrelated'})
                return m.HostProbe(identity, (), (), True)
            with guard.claim(IDENTITY) as lease:
                with self.assertRaisesRegex(ValueError, 'terminal'):
                    lease.complete(probe=replaced, terminal_evidence=terminal)
            self.assertEqual(json.loads((root/'serial.json').read_text())['active']['identity'], IDENTITY)

    def test_linux_cannot_interpret_D_ledger_path_as_second_local_authority(self):
        m=self.authority()
        with patch.object(m.os,'name','posix'):
            with self.assertRaisesRegex(ValueError,'native_Windows'):
                m.paid_gate({'vm_runner':{'paid_enabled':True}})

    def test_paid_gate_closed_without_an_explicit_new_freeze(self):
        m = self.authority()
        for config in ({}, {'vm_runner': {'paid_enabled': False}},
                       {'vm_runner': {'paid_enabled': True}}):
            with self.subTest(config=config), self.assertRaises(ValueError): m.paid_gate(config)

    def test_paid_gate_accepts_only_canonical_ledger_and_preserves_unknown_prefix(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, prefix = self.fixture(m, root)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                grant = m.paid_gate(config)
                self.assertEqual(grant['ledger_records_prefix'], prefix)
                original = ledger.read_bytes()
                self.assertEqual(m.paid_gate(config)['limit_cny'], 200)
                self.assertEqual(ledger.read_bytes(), original)
                self.assertFalse(pathlib.Path(str(ledger)+'.lock').exists())
                alternate = root/'copy.json'; alternate.write_bytes(original)
                wrong = copy.deepcopy(config); wrong['ledger_path'] = str(alternate)
                with self.assertRaisesRegex(ValueError, 'canonical'): m.paid_gate(wrong)
                book = json.loads(original); book['records'][0]['status'] = 'settled'
                book['records'][0]['cost_cny'] = 0
                write(ledger, book)
                with self.assertRaisesRegex(ValueError, 'prefix'): m.paid_gate(config)

    def test_paid_gate_rejects_stale_mismatched_redirected_and_missing_evidence(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                for mutate in (
                    lambda c: c['provider'].update(model='other-model'),
                    lambda c: c['vm_authority'].update(account_identity_sha256='3'*64),
                    lambda c: c['vm_authority'].update(account_evidence_sha256='4'*64)):
                    wrong = copy.deepcopy(config); mutate(wrong)
                    with self.assertRaises(ValueError): m.paid_gate(wrong)
                future = datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(seconds=301)
                with self.assertRaisesRegex(ValueError, 'fresh'): m.paid_gate(config, now=future)
                evidence = pathlib.Path(config['vm_authority']['account_evidence_path'])
                row = json.loads(evidence.read_text()); row['responses'][0]['redirects'] = 1
                config['vm_authority']['account_evidence_sha256'] = write(evidence, row)
                frozen = pathlib.Path(config['vm_authority']['refreeze_path'])
                freeze = json.loads(frozen.read_text())
                freeze['account_evidence_sha256'] = config['vm_authority']['account_evidence_sha256']
                freeze['config_sha256'] = m.bound_config_sha256(config)
                config['vm_authority']['refreeze_sha256'] = write(frozen, freeze)
                with self.assertRaisesRegex(ValueError, 'response'): m.paid_gate(config)
                evidence.unlink()
                with self.assertRaises(ValueError): m.paid_gate(config)

    def test_new_freeze_cannot_invent_replacement_historical_unknown_records(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            book = json.loads(ledger.read_text()); book['records'][0]['id'] = 'invented-old-reservation'
            write(ledger, book)
            frozen = pathlib.Path(config['vm_authority']['refreeze_path'])
            freeze = json.loads(frozen.read_text()); freeze['ledger_records_prefix'] = book['records']
            config['vm_authority']['refreeze_sha256'] = write(frozen, freeze)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                with self.assertRaisesRegex(ValueError, 'historical'): m.paid_gate(config)

    def test_response_from_another_endpoint_cannot_authorize_paid(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            evidence = pathlib.Path(config['vm_authority']['account_evidence_path'])
            row = json.loads(evidence.read_text())
            row['responses'][0]['url'] = 'https://other.invalid/user/balance'
            config['vm_authority']['account_evidence_sha256'] = write(evidence, row)
            frozen = pathlib.Path(config['vm_authority']['refreeze_path'])
            freeze = json.loads(frozen.read_text())
            freeze['account_evidence_sha256'] = config['vm_authority']['account_evidence_sha256']
            freeze['config_sha256'] = m.bound_config_sha256(config)
            config['vm_authority']['refreeze_sha256'] = write(frozen, freeze)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                with self.assertRaisesRegex(ValueError, 'response'): m.paid_gate(config)

    def test_ledger_concurrent_reserves_settle_under_existing_agent_lock_domain(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, prefix = self.fixture(m, root)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                adapter = m.HostLedger(config)
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    tickets = list(pool.map(lambda _: adapter.reserve('1', 'synthetic-http'), range(16)))
                self.assertEqual(len(set(tickets)), 16)
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(lambda ticket: adapter.settle(ticket, '0.5', {'total_tokens': 1}), tickets))
                book = json.loads(ledger.read_text())
                self.assertEqual(book['records'][:76], prefix)
                self.assertEqual(len(book['records']), 92)
                self.assertEqual(adapter.summary()['spent_cny'], 8)
                self.assertEqual(adapter.summary()['reserved_cny'], 7.6)
                with self.assertRaisesRegex(ValueError, 'historical'):
                    adapter.settle('historical-0', 0, {})
                with self.assertRaisesRegex(ValueError, 'already_settled'):
                    adapter.settle(tickets[0], 0, {})

    def test_controlled_group_uses_host_authority_account_cap_on_each_reservation(self):
        m=self.authority()
        from tools.evident_eval import controlled_runtime as runtime
        self.assertTrue(hasattr(runtime,'shared_ledger'),'VM runtime must use the sole host authority')
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp); config,ledger,prefix=self.fixture(m,root)
            with patch.object(m,'CANONICAL_LEDGER',ledger):
                raw=runtime.shared_ledger(config,ledger,200)
                class Deadline:
                    def remaining(self): return 1
                group=runtime.GroupLedger(raw,prefix,m.D(200),ValueError,Deadline())
                group.reserve(90,'synthetic-model')
                with self.assertRaisesRegex(ValueError,'budget'):
                    group.reserve(11,'synthetic-model')
                self.assertEqual(len(raw.load()['records']),77)

    def test_ledger_never_initializes_missing_authority_or_exceeds_balance(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                adapter = m.HostLedger(config)
                with self.assertRaisesRegex(ValueError, 'budget'): adapter.reserve(101, 'too-large')
                adapter.reserve(90, 'one')
                with self.assertRaisesRegex(ValueError, 'budget'): adapter.reserve(11, 'two')
                ledger.unlink()
                with self.assertRaises(ValueError): m.HostLedger(config)
                self.assertFalse(ledger.exists())

    def test_group_ledger_style_save_cannot_bypass_account_reservation_cap(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            with patch.object(m, 'CANONICAL_LEDGER', ledger):
                adapter = m.HostLedger(config)
                with adapter.lock():
                    book = adapter.load()
                    book['records'].append({'id': 'group-ticket', 'status': 'unsettled',
                        'stage': 'group-http', 'reservation_cny': 101})
                    with self.assertRaisesRegex(ValueError, 'budget'): adapter.save(book)
                self.assertEqual(len(adapter.load()['records']), 76)

    def test_old_agent_first_byte_lock_blocks_host_reservation_until_release(self):
        m = self.authority()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); config, ledger, _ = self.fixture(m, root)
            # Independent fixture uses the frozen Agent's exact lock primitives,
            # without importing or running Agent code.
            code = ('import os,sys; f=open(sys.argv[1],"a+b"); '
                    'f.seek(0); f.write(b"0"); f.flush(); f.seek(0); '
                    '\nif os.name=="nt":\n import msvcrt; msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)'
                    '\nelse:\n import fcntl; fcntl.flock(f,fcntl.LOCK_EX)'
                    '\nprint("locked",flush=True); sys.stdin.readline()')
            child = subprocess.Popen([sys.executable, '-c', code, str(ledger)+'.lock'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'locked')
                with patch.object(m, 'CANONICAL_LEDGER', ledger):
                    adapter = m.HostLedger(config)
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        pending = pool.submit(adapter.reserve, 1, 'host-http')
                        time.sleep(0.1)
                        self.assertFalse(pending.done())
                        self.assertEqual(len(json.loads(ledger.read_text())['records']), 76)
                        child.communicate('\n', timeout=10)
                        self.assertTrue(pending.result(timeout=10))
            finally:
                if child.poll() is None: child.communicate('\n', timeout=10)
            self.assertEqual(child.returncode, 0)


if __name__ == '__main__': unittest.main()
