"""Offline production-entry and persistent accounting regressions; no network."""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import shutil
import unittest
import urllib.error
import subprocess
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT))
from src.budget import Ledger, CaseBudget
from src.controller import SYSTEM
from src import main
from tools import threecase_evaluation_runtime as runtime


class Response(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *args): self.close()


class ExactLedgerLimitTests(unittest.TestCase):
    def test_equal_decimal_fee_spelling_preserves_exact_http_caps(self):
        for calls in (12, None):
            expected = runtime._ledger_limits(calls)
            for cost in ('1', '1.0', '1.00'):
                actual = {**expected, 'max_cny': cost}
                self.assertTrue(runtime._same_ledger_limits(actual, expected))

    def test_changed_money_or_http_shape_remains_rejected(self):
        for calls in (12, None):
            expected = runtime._ledger_limits(calls)
            for cost in ('1.1', '0.9', 'NaN', 'Infinity', None, True):
                self.assertFalse(runtime._same_ledger_limits({**expected, 'max_cny': cost}, expected))
            for key, value in (('max_attempts', 13), ('provider_limits', {'deepseek': 13}),
                               ('stage_limits', {'case1': 13})):
                self.assertFalse(runtime._same_ledger_limits({**expected, key: value}, expected))
            self.assertFalse(runtime._same_ledger_limits({**expected, 'extra': None}, expected))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / 'registry.json'
        self.snapshot = self.root / 'agent'
        shutil.copytree(ROOT / 'agent', self.snapshot, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.bindings = []
        for index in range(1, 4):
            source = self.root / ('source%d.json' % index)
            Ledger(source, 1, 12, {'deepseek': 12})
            workspace = self.root / ('case%d' % index)
            (workspace / 'work/repo/input').mkdir(parents=True)
            (workspace / 'work/repo/input/probe.txt').write_text('original\n', encoding='utf-8')
            (workspace / 'input').mkdir()
            (workspace / 'input/initial-build.log').write_text('fatal error: example.h missing\n', encoding='utf-8')
            (workspace / 'input/task.json').write_text(json.dumps({'case_id': 'case-%d' % index}), encoding='utf-8')
            output = workspace / 'output/runtime-state'
            self.bindings.append(dict(index=index, case_id='case-%d' % index,
                source_ledger_path=str(source), source_ledger_sha256=runtime.file_sha(source),
                workspace=str(workspace), ledger_path=str(output / 'budget-ledger.json'),
                case_budget_path=str(output / 'case-budget.json')))
        self.environment = dict(BB_AGENT_ALLOW_NETWORK='1', BB_AGENT_PROVIDER='deepseek',
            DEEPSEEK_API_KEY='offline-secret-only', BB_AGENT_INPUT_CNY_PER_M='2',
            BB_AGENT_OUTPUT_CNY_PER_M='8', BB_AGENT_PRICING_BASIS='frozen ceiling',
            BB_AGENT_MAX_ATTEMPTS='12', BB_AGENT_MAX_SECONDS='600',
            BB_AGENT_TOKEN_LIMIT='80000', BB_AGENT_MAX_OUTPUT='4096', BB_AGENT_MAX_CNY='1',
            BB_AGENT_RAG='1', BB_AGENT_CODE_COMMIT='572af2c9e216b8c53479d2d823f92e991368ceca')

    def initialize(self):
        return runtime.initialize_case_registry(self.registry, self.bindings,
            dict(http=94, tokens=797917, cost_cny='1.769378', builds=12))

    def config(self, index=1, mode='case'):
        return runtime.prepare_official(self.bindings[index-1]['workspace'], self.snapshot,
            self.root / ('evidence%d-%s' % (index, mode)), environment=self.environment,
            registry_path=self.registry, case_index=index, mode=mode)

    def execute(self, config, response=None, error=None):
        class Opener:
            def open(inner, request, timeout=None):
                self.actual_body = request.data
                if error: raise error
                return Response(response or json.dumps({'status': 'completed',
                    'output': [{'type': 'function_call', 'call_id': 'done', 'name': 'finish',
                        'arguments': '{"message":"No verified repair"}'}],
                    'usage': {'input_tokens': 100, 'output_tokens': 10}}).encode())
        with patch.dict(os.environ, config['environment'], clear=True), \
             patch('urllib.request.build_opener', return_value=Opener()):
            undo = runtime.install_hooks(config)
            try: result = main.main()
            finally: undo()
        return runtime.close_official(config, result)

    def test_seed_bytes_caps_and_registry_history_are_exact(self):
        registry = self.initialize()
        self.assertEqual(registry['limits'], {'max_http': 36, 'max_cny': '3'})
        for item in self.bindings:
            self.assertEqual(Path(item['source_ledger_path']).read_bytes(), Path(item['ledger_path']).read_bytes())
            self.assertFalse(Path(item['case_budget_path']).exists())

    def test_initialize_cannot_reseed_existing_registry(self):
        self.initialize()
        with self.assertRaises(runtime.RuntimeBindingError): self.initialize()

    def test_missing_seed_or_modified_source_fails_closed(self):
        self.bindings[0]['source_ledger_sha256'] = 'a' * 64
        with self.assertRaises(runtime.RuntimeBindingError): self.initialize()
        self.assertFalse(self.registry.exists())

    def test_missing_canonical_ledger_does_not_recreate(self):
        self.initialize(); Path(self.bindings[0]['ledger_path']).unlink()
        with self.assertRaises(runtime.RuntimeBindingError): self.config()
        self.assertFalse(Path(self.bindings[0]['ledger_path']).exists())

    def test_moved_workspace_is_rejected(self):
        self.initialize()
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime.prepare_official(self.root / 'elsewhere', self.snapshot, self.root / 'ev',
                environment=self.environment, registry_path=self.registry, case_index=1)

    def test_real_main_preflight_never_reserves_or_starts_canonical_deadline(self):
        self.initialize(); before = Path(self.bindings[0]['ledger_path']).read_bytes()
        config = self.config(mode='preflight'); result = self.execute(config)
        self.assertEqual(result['actual_http'], 0)
        self.assertFalse(Path(self.bindings[0]['case_budget_path']).exists())
        self.assertEqual(Path(self.bindings[0]['ledger_path']).read_bytes(), before)
        wire = json.loads(Path(config['evidence'], 'preflight-request.json').read_text())
        self.assertEqual(wire['instructions'], SYSTEM)
        self.assertEqual(wire['model'], 'deepseek-flash')
        self.assertEqual(wire['reasoning'], {'effort': 'none'})
        self.assertTrue(result['preflight']['normal_request_fits'])
        self.assertTrue(result['preflight']['finish_request_fits'])

    def test_preflight_captured_wire_does_not_hide_nonzero_official_exit(self):
        self.initialize(); config = self.config(mode='preflight')
        with patch.dict(os.environ, config['environment'], clear=True), \
             patch('urllib.request.build_opener') as opener:
            undo = runtime.install_hooks(config)
            try:
                self.assertEqual(main.main(), 0)
                opener.return_value.open.assert_not_called()
            finally: undo()
        self.assertTrue((Path(config['evidence']) / 'preflight-request.json').exists())
        self.assertTrue((Path(config['evidence']) / 'preflight.json').exists())
        # A later formal output failure may follow successful Plan capture. The
        # startup contract still requires the actual module process to exit0.
        with self.assertRaisesRegex(runtime.RuntimeBindingError, 'preflight_official_process_failed'):
            runtime.close_official(config, 1)
        self.assertFalse((Path(config['evidence']) / 'runtime-receipt.json').exists())
        self.assertFalse(Path(self.bindings[0]['case_budget_path']).exists())

    def test_actual_main_preserves_system_rag_and_default_ledger_tightening(self):
        self.initialize(); config = self.config(); result = self.execute(config)
        self.assertEqual(result['actual_http'], 1)
        self.assertEqual(json.loads(self.actual_body)['instructions'], SYSTEM)
        state = json.loads(Path(self.bindings[0]['ledger_path']).read_text())
        self.assertEqual(state['limits']['max_attempts'], 12)
        self.assertEqual(Decimal(state['limits']['max_cny']), Decimal(1))
        self.assertEqual(state['limits']['provider_limits'], {'deepseek': 12})
        self.assertTrue(result['accounting_closed'])
        self.assertEqual(result['known_tokens'], 110)
        self.assertEqual(result['ledger']['records'][0]['stage'], 'case1')
        self.assertNotIn('offline-secret-only', json.dumps(result))

    def test_case_cannot_restart_even_without_any_send(self):
        self.initialize(); self.config()
        with self.assertRaises(runtime.RuntimeBindingError): self.config()

    def test_connection_errors_count_all_three_actual_attempts_and_keep_reservation(self):
        self.initialize(); result = self.execute(self.config(), error=urllib.error.URLError('offline'))
        self.assertEqual(result['actual_http'], 3)
        self.assertEqual(result['unknown_attempts'], 3)
        self.assertGreater(result['unknown_reserved_tokens'], 0)
        self.assertGreater(result['unknown_reserved_cny'], 0)
        self.assertTrue(result['accounting_closed'])

    def test_invalid_usage_remains_reserved_not_refunded(self):
        self.initialize(); response = json.dumps({'status': 'completed', 'output': [
            {'type': 'function_call', 'call_id': 'done', 'name': 'finish', 'arguments': '{}'}]}).encode()
        result = self.execute(self.config(), response=response)
        self.assertEqual(result['unknown_attempts'], 1)
        self.assertGreater(result['unknown_reserved_tokens'], 0)

    def test_durable_marker_failure_never_calls_network(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1)
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        called = []
        recorder = runtime.TransportRecorder(config, lambda req, timeout: called.append(req))
        import urllib.request
        with patch.object(runtime, 'save_new', side_effect=OSError('write failed')):
            with self.assertRaises((OSError, runtime.RuntimeBindingError)):
                recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
        self.assertEqual(called, [])

    def test_duplicate_pending_reservation_is_not_sent(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1); budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        for _ in range(2):
            ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        import urllib.request
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime.TransportRecorder(config, lambda req, timeout: self.fail('network')).open(
                urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)

    def test_crash_pending_requests_are_postmortem_settled_unknown(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1); budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        import urllib.request
        recorder = runtime.TransportRecorder(config, lambda *args, **kwargs: (_ for _ in ()).throw(SystemExit(99)))
        with self.assertRaises(SystemExit): recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
        result = runtime.close_official(config, 99)
        self.assertEqual(result['actual_http'], 1)
        self.assertEqual(result['unknown_attempts'], 1)
        self.assertTrue(result['postmortem_settled'])

    def test_case3_cannot_start_before_case1_and_case2_close(self):
        self.initialize()
        with self.assertRaises(runtime.RuntimeBindingError): self.config(index=3)

    def test_actual_subprocess_module_preflight_has_zero_http_and_no_canonical_timer(self):
        self.initialize()
        before = runtime.agent_identity(self.snapshot)
        result = runtime.run_official(self.bindings[0]['workspace'], self.snapshot,
            self.root / 'subprocess-preflight', environment=self.environment,
            registry_path=self.registry, case_index=1, mode='preflight')
        self.assertEqual(result['returncode'], 0)
        self.assertEqual(result['actual_http'], 0)
        self.assertEqual(result['command'][1:], ['-B', '-m', 'src.main'])
        self.assertEqual(runtime.agent_identity(self.snapshot), before)
        self.assertFalse(Path(self.bindings[0]['case_budget_path']).exists())

    def test_wire_response_write_failure_is_infrastructure_stop(self):
        self.initialize(); config = self.config()
        original = runtime.save_new
        def failing(path, value):
            if str(path).endswith('.response.json'): raise OSError('fault injection')
            return original(path, value)
        with patch.object(runtime, 'save_new', side_effect=failing):
            with self.assertRaises(runtime.RuntimeBindingError): self.execute(config)
        ledger = json.loads(Path(config['ledger_path']).read_text())
        self.assertGreater(len(ledger['records']), 0)
        self.assertTrue(all(r['accounting'] == 'unknown' for r in ledger['records']))

    def test_partial_registry_initialization_is_not_reseeded(self):
        original = runtime._atomic
        with patch.object(runtime, '_atomic', side_effect=OSError('final registry write')):
            with self.assertRaises(OSError): self.initialize()
        self.assertEqual(json.loads(self.registry.read_text())['phase'], 'initializing')
        with self.assertRaises(runtime.RuntimeBindingError): self.config()
        with self.assertRaises(runtime.RuntimeBindingError): self.initialize()

    def test_runtime_configuration_cannot_change_between_cases(self):
        self.initialize(); result = self.execute(self.config())
        self.assertEqual(result['actual_http'], 1)
        self.environment['BB_AGENT_CHECKPOINT_ROUNDS'] = '3'
        with self.assertRaises(runtime.RuntimeBindingError): self.config(index=2)

    def test_closed_receipt_deletion_blocks_next_case(self):
        self.initialize(); config = self.config(); self.execute(config)
        (Path(config['evidence']) / 'runtime-receipt.json').unlink()
        with self.assertRaises(runtime.RuntimeBindingError): self.config(index=2)

    def test_ledger_prefix_deletion_blocks_network(self):
        self.initialize(); config = self.config(); self.execute(config)
        path = Path(config['ledger_path']); state = json.loads(path.read_text())
        state['records'] = []; path.write_text(json.dumps(state))
        ledger = Ledger(path, 1); ledger.reserve('deepseek', 'case1', 2, 512, 2.0, 8.0, 'frozen ceiling')
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12); budget.reserve(2, 512)
        import urllib.request
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime.TransportRecorder(config, lambda *a, **k: self.fail('network')).open(
                urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)

    def test_runtime_raw_escaped_credential_is_redacted(self):
        self.initialize(); config = self.config()
        recorder = runtime.TransportRecorder(config, lambda *a, **k: None)
        raw = b'{"reflected":"\\u006f\\u0066\\u0066\\u006c\\u0069\\u006e\\u0065-secret-only"}'
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'offline-secret-only'}):
            recorder.record_response({'id': 'example'}, raw)
        record = json.loads((Path(config['evidence']) / 'wire/example.response.json').read_text())
        self.assertTrue(record['credential_redacted'])
        self.assertNotIn('secret-only', record['text'])

    def test_smoke_shared_generation_mismatch_is_rejected_before_any_transport(self):
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime.run_smoke(self.snapshot, self.bindings[0]['workspace'], self.root / 'smoke',
                {'path': str(self.root / 'outer'), 'authority': {}, 'generation': 'approved', 'create': False},
                'other', self.environment)

    def test_smoke_consumes_existing_shared_counter_and_not_production_registry(self):
        from tools.loop_budget import SharedLoopBudget, SmokeLedgerAdapter
        authority = dict(loop_id='offline-existing-loop', history_sha256='a'*64,
            history_totals={'http': 90, 'builds': 10, 'cost_cny': '1.692838'},
            provider_identity='b'*64, pricing_basis='frozen ceiling')
        shared_path = self.root / 'shared.json'
        shared = SharedLoopBudget(shared_path, create=True, **authority)
        prior = SmokeLedgerAdapter(shared, Ledger(self.root / 'old-local.json', 3, 6, {'deepseek': 6}), 'old')
        for _ in range(4):
            ident = prior.reserve('deepseek', 'smoke', 2, 512, 2, 8, 'frozen ceiling')
            prior.mark_sent(ident, body_sha256='c'*64, input_bytes=2)
            prior.settle(ident, {'prompt_tokens': 100, 'completion_tokens': 10})
        self.initialize(); registry_before = self.registry.read_bytes()
        class Opener:
            def open(inner, request, timeout=None):
                return Response(json.dumps({'status': 'completed', 'output': [{
                    'type': 'function_call', 'call_id': 'done', 'name': 'finish', 'arguments': '{}'}],
                    'usage': {'input_tokens': 100, 'output_tokens': 10}}).encode())
        with patch('urllib.request.build_opener', return_value=Opener()):
            result = runtime.run_smoke(self.snapshot, self.bindings[0]['workspace'], self.root / 'smoke',
                {'path': str(shared_path), 'authority': authority, 'generation': 'new', 'create': False},
                'new', self.environment)
        self.assertEqual(result['actual_http'], 1)
        self.assertEqual(result['shared_after_actual_http'], 5)
        self.assertFalse(result['interface_passed'])
        self.assertEqual(self.registry.read_bytes(), registry_before)
        with self.assertRaises((runtime.RuntimeBindingError, FileExistsError)):
            runtime.run_smoke(self.snapshot, self.bindings[0]['workspace'], self.root / 'smoke',
                {'path': str(shared_path), 'authority': authority, 'generation': 'new', 'create': False},
                'new', self.environment)

    def test_production_timeout_is_600_and_missing_agent_report_is_explicit(self):
        self.initialize(); waits = []; killed = []
        def launch(command, **kwargs):
            # Fault-injection emulates a started official process with a durable
            # reservation, killed before it could produce its Agent run report.
            binding = self.bindings[0]
            ledger = Ledger(binding['ledger_path'], 1, 12, {'deepseek': 12})
            budget = CaseBudget(state_path=binding['case_budget_path'], max_calls=12)
            ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
            config = runtime._json(Path(kwargs['env']['BB_HOST_HOOK_CONFIG']))
            import urllib.request
            recorder = runtime.TransportRecorder(config, lambda *a, **k: (_ for _ in ()).throw(SystemExit(99)))
            with self.assertRaises(SystemExit):
                recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
            class Process:
                def wait(inner, timeout=None):
                    waits.append(timeout)
                    if len(waits) == 1: raise subprocess.TimeoutExpired(command, timeout)
                    return -9
                def kill(inner): killed.append(True)
            return Process()
        with patch.object(subprocess, 'Popen', side_effect=launch):
            result = runtime.run_official(self.bindings[0]['workspace'], self.snapshot,
                self.root / 'timeout-process', environment=self.environment,
                registry_path=self.registry, case_index=1)
        self.assertEqual(waits, [600, None])
        self.assertEqual(killed, [True])
        self.assertTrue(result['timed_out'])
        self.assertEqual(result['host_termination']['kind'], 'host_model_timeout')
        self.assertFalse(result['agent_report_present'])
        self.assertEqual(result['actual_http'], 1)
        self.assertEqual(result['unknown_attempts'], 1)
        self.assertTrue(result['accounting_closed'])
        self.assertFalse((Path(self.bindings[0]['workspace']) / 'output/runtime-state/run-report.json').exists())

    def test_killed_inflight_response_is_host_unknown_evidence_not_model_response(self):
        self.initialize(); waits = []; killed = []
        def launch(command, **kwargs):
            binding = self.bindings[0]
            ledger = Ledger(binding['ledger_path'], 1, 12, {'deepseek': 12})
            budget = CaseBudget(state_path=binding['case_budget_path'], max_calls=12)
            ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
            config = runtime._json(Path(kwargs['env']['BB_HOST_HOOK_CONFIG']))
            import urllib.request
            # The real recorder has saved request and sent intent, but read has
            # not returned. A killed child cannot run record_error or save bytes.
            recorder = runtime.TransportRecorder(config, lambda *a, **k: Response(b''))
            recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
            class Process:
                def wait(inner, timeout=None):
                    waits.append(timeout)
                    if len(waits) == 1: raise subprocess.TimeoutExpired(command, timeout)
                    return -9
                def kill(inner): killed.append(True)
            return Process()
        with patch.object(subprocess, 'Popen', side_effect=launch):
            result = runtime.run_official(self.bindings[0]['workspace'], self.snapshot,
                self.root / 'inflight-timeout', environment=self.environment,
                registry_path=self.registry, case_index=1)
        self.assertEqual(waits, [600, None]); self.assertEqual(killed, [True])
        self.assertTrue(result['accounting_closed']); self.assertTrue(result['timed_out'])
        self.assertEqual(result['actual_http'], 1); self.assertEqual(result['unknown_attempts'], 1)
        self.assertGreater(result['unknown_reserved_tokens'], 0)
        self.assertGreater(result['unknown_reserved_cny'], 0)
        wire = self.root / 'inflight-timeout/wire'
        self.assertEqual(len(list(wire.glob('*.host-no-response.json'))), 1)
        self.assertEqual(list(wire.glob('*.response.json')), [])
        self.assertEqual(list(wire.glob('*.error.json')), [])
        proof = runtime._json(next(wire.glob('*.host-no-response.json')))
        sent = runtime._json(next(wire.glob('*.sent.json')))
        self.assertEqual(proof['id'], sent['id'])
        self.assertEqual(proof['case_record_id'], sent['case_record_id'])
        self.assertEqual(proof['nonce'], result['nonce'])
        self.assertTrue(proof['unknown_usage_reserved'])
        self.assertEqual(proof['process_sha256'], runtime.file_sha(self.root / 'inflight-timeout/process.json'))
        self.assertFalse(result['agent_report_present'])
        self.assertEqual(runtime._registry(self.registry)['cases'][0]['status'], 'closed')

    def test_inflight_no_response_without_confirmed_timeout_is_still_hard_stop(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1, 12, {'deepseek': 12})
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        import urllib.request
        recorder = runtime.TransportRecorder(config, lambda *a, **k: Response(b''))
        recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
        with self.assertRaisesRegex(runtime.RuntimeBindingError, 'wire_response_or_failure_evidence_missing'):
            runtime.close_official(config, 1)
        self.assertEqual(list((Path(config['evidence']) / 'wire').glob('*.host-no-response.json')), [])

    def test_timeout_flag_without_actual_process_record_cannot_close_missing_response(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1, 12, {'deepseek': 12})
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        import urllib.request
        runtime.TransportRecorder(config, lambda *a, **k: Response(b'')).open(
            urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
        with self.assertRaises(runtime.RuntimeBindingError):
            runtime.close_official(config, -9, timed_out=True)
        self.assertEqual(list((Path(config['evidence']) / 'wire').glob('*.host-no-response.json')), [])

    def test_inflight_timeout_wrong_process_binding_cannot_replace_missing_response(self):
        self.initialize(); config = self.config()
        ledger = Ledger(config['ledger_path'], 1, 12, {'deepseek': 12})
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        ledger.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling'); budget.reserve(2, 512)
        import urllib.request
        runtime.TransportRecorder(config, lambda *a, **k: Response(b'')).open(
            urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
        proof = dict(timed_out=True, process_exit_confirmed=True, nonce=config['nonce'],
            case_id=config['case_id'], returncode=-9, deadline_seconds=600,
            command=[sys.executable, '-B', '-m', 'src.main'], cwd=config['agent_snapshot'])
        for field, wrong in (('nonce', 'different-attempt'), ('case_id', 'different-case'),
                ('returncode', 0), ('deadline_seconds', 900), ('command', ['different-entry']),
                ('cwd', 'different-snapshot'), ('timed_out', False), ('process_exit_confirmed', False)):
            with self.subTest(field=field):
                (Path(config['evidence']) / 'process.json').write_text(
                    json.dumps({**proof, field: wrong}), encoding='utf-8')
                with self.assertRaisesRegex(runtime.RuntimeBindingError, 'inflight_timeout_process_evidence_untrusted'):
                    runtime.close_official(config, -9, timed_out=True)
                self.assertEqual(list((Path(config['evidence']) / 'wire').glob('*.host-no-response.json')), [])


if __name__ == '__main__': unittest.main()
