import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from src.budget import Ledger
from src.provider import Provider, IncompleteResponse
import test_controller as fixtures


class RuntimeTests(unittest.TestCase):
    setUp = fixtures.Controller.setUp
    def test_slow_rounds_stop_before_another_request(self):
        from src.runtime import TimeBudget
        clock = [0.0]
        budget = TimeBudget(started=0, clock=lambda: clock[0])
        class Slow:
            calls = 0
            def request(self, *args, **kwargs):
                self.calls += 1
                clock[0] += 50
                return fixtures.response(fixtures.call('read_log', {'start': self.calls, 'end': self.calls}, cid='slow-'+str(self.calls)))
        model = Slow()
        from src.controller import AutoRepairClient
        client = AutoRepairClient(self.ctx, model, time_budget=budget)
        client.dispatch = lambda *args: {'success': True, 'observation': model.calls}
        result = client.run()
        self.assertEqual(model.calls, 23)
        self.assertEqual(result['stop_reason'], 'time_budget_exhausted')
        self.assertLess(result['elapsed_seconds'], 1200)

    def test_initialization_consumes_same_budget(self):
        from src.runtime import TimeBudget
        from src.controller import AutoRepairClient
        budget = TimeBudget(started=0, clock=lambda: 1140)
        class Never:
            def request(self, *args, **kwargs):
                raise AssertionError('must not call model')
        result = AutoRepairClient(self.ctx, Never(), time_budget=budget).run()
        self.assertEqual(result['stop_reason'], 'time_budget_exhausted')

    def test_soft_stop_writes_completion_and_preserves_applied_edit(self):
        from src.main import run_worker
        from src.runtime import TimeBudget
        from src.file_tools import Files
        clock = [0.0]
        budget = TimeBudget(started=0, clock=lambda: clock[0])
        files = Files(self.ctx.repo)
        initial = files.read('README')
        class Model:
            def request(self, *args, **kwargs):
                files.replace('README', 'already repaired\n', initial['sha256'])
                clock[0] = 1140
                return fixtures.response(fixtures.call('finish', {'summary':'done'}))
        with patch.dict(os.environ, {'BB_WORKSPACE':str(self.root)}), \
             patch('src.provider.provider_from_environment', return_value=Model()), \
             patch('src.main.TimeBudget.from_environment', return_value=budget):
            self.assertEqual(run_worker(), 0)
        protocol = json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(protocol['status'], 'completed')
        self.assertIn('time_budget_exhausted', protocol['message'])
        self.assertEqual((self.ctx.repo/'README').read_text(), 'already repaired\n')

    def test_tools_are_not_run_after_request_consumes_work_budget(self):
        from src.controller import AutoRepairClient
        from src.runtime import TimeBudget
        clock = [0.0]
        class Model:
            def request(self, *args, **kwargs):
                clock[0] = 1140
                return fixtures.response(fixtures.call('get_file_content_tool', {'file_path':'README'}))
        client = AutoRepairClient(self.ctx, Model(), time_budget=TimeBudget(started=0, clock=lambda:clock[0]))
        with patch.object(client, 'dispatch', side_effect=AssertionError('tool started after deadline')):
            self.assertEqual(client.run()['stop_reason'], 'time_budget_exhausted')

    def test_formal_entrypoint_supervises_stuck_worker(self):
        # Copy production code, replacing only the external model factory.
        package = self.root/'package'
        (package/'src').mkdir(parents=True)
        source = pathlib.Path(__file__).resolve().parents[1]/'src'
        for path in source.glob('*.py'):
            shutil.copy2(path, package/'src'/path.name)
        shutil.copy2(source/'prompt.txt', package/'src/prompt.txt')
        with (package/'src/provider.py').open('a', encoding='utf-8') as stream:
            stream.write('\ndef provider_from_environment(*args):\n'
                         '    class Stuck:\n'
                         '        def request(self, *args, **kwargs):\n'
                         '            time.sleep(30)\n'
                         '    return Stuck()\n')
        env = {**os.environ, 'BB_WORKSPACE':str(self.root), 'EVIDENT_RUN_SECONDS':'1'}
        started = time.monotonic()
        run = subprocess.run([sys.executable,'-B','-m','src.main'],cwd=package,env=env,
                             capture_output=True,timeout=5)
        self.assertEqual(run.returncode, 124, run.stdout+run.stderr)
        self.assertLess(time.monotonic()-started, 4)
        self.assertTrue((self.root/'output/runtime-error.json').is_file())
        self.assertFalse((self.root/'output/agent-result.json').exists())


class DeadlineTests(unittest.TestCase):
    def test_policy_caps_and_rejects_invalid_values(self):
        from src.runtime import TimeBudget
        for value in ['1201', 'nan', 'inf', '-1', '0']:
            with self.assertRaises(ValueError):
                TimeBudget.from_environment({'EVIDENT_RUN_SECONDS': value})
        budget = TimeBudget(started=0, clock=lambda: 1130)
        self.assertEqual(budget.request_timeout(180), 10)
        self.assertEqual(TimeBudget(started=0, clock=lambda: 0).request_timeout(900), 600)

    def test_blocking_transport_has_wall_clock_limit_and_no_retry(self):
        from src.runtime import TimeBudget
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            calls = []
            def blocked(raw):
                calls.append(raw)
                time.sleep(1)
            provider = Provider('fake', Ledger(root/'ledger', 30), root/'wire', transport=blocked,
                                timeout=.05, time_budget=TimeBudget())
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                provider.request([], [], 'test')
            self.assertLess(time.monotonic()-started, .5)
            self.assertEqual(len(calls), 1)

    def test_incomplete_response_is_not_regenerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            calls = []
            def transport(raw):
                calls.append(raw)
                return {'status':'incomplete', 'incomplete_details':{'reason':'max_output_tokens'}}
            provider = Provider('fake', Ledger(root/'ledger',30), root/'wire', transport=transport)
            with self.assertRaises(IncompleteResponse):
                provider.request([], [], 'test')
            self.assertEqual(len(calls), 1)

    def test_supervisor_kills_blocking_worker(self):
        from src.runtime import TimeBudget, supervise
        with tempfile.TemporaryDirectory() as tmp:
            started = time.monotonic()
            result = supervise([sys.executable, '-c', 'import time;time.sleep(30)'],
                               pathlib.Path(tmp), TimeBudget(total=.3))
            self.assertEqual(result, 124)
            self.assertLess(time.monotonic()-started, 3)
            diagnostic = json.loads((pathlib.Path(tmp)/'runtime-error.json').read_text())
            self.assertEqual(diagnostic['reason'], 'hard_time_limit')
            self.assertFalse((pathlib.Path(tmp)/'agent-result.json').exists())
