from contextlib import redirect_stdout
from io import StringIO
import errno
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
from src import __version__
from src.common import AgentError
from src.direct_controller import specs
from src.runtime_config import RuntimeConfig


class HostedIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.token=self.root/'token';self.token.write_text('synthetic-platform-token')
        self.env={'BB_MODEL_BASE_URL':'http://127.0.0.1:12345/v1','BB_MODEL_NAME':'platform-alias','BB_MODEL_TOKEN_FILE':str(self.token)}

    def provider(self):
        from src.hosted_provider import HostedProvider
        return HostedProvider(self.env,tool_specs=specs())

    def reply(self,usage=None):
        return {'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
            'reasoning_content':'preserved reasoning','tool_calls':[{'id':'fixture-call','type':'function',
            'function':{'name':'finish','arguments':'{}'}}]}}],
            'usage':usage if usage is not None else {'prompt_tokens':50,'completion_tokens':10}}

    def test_injected_profile_needs_no_personal_key_and_uses_platform_accounting(self):
        with patch.dict(os.environ,self.env,clear=True):cfg=RuntimeConfig.from_env()
        self.assertEqual(cfg.provider,'organizer');self.assertTrue(cfg.hosted)
        self.assertEqual(cfg.transport_retries,0)

    def test_partial_injection_cannot_fall_back_to_personal_provider(self):
        env={'BB_MODEL_NAME':'platform-alias','BB_AGENT_PROVIDER':'deepseek','BB_AGENT_ALLOW_NETWORK':'1','DEEPSEEK_API_KEY':'personal'}
        with patch.dict(os.environ,env,clear=True),self.assertRaises(AgentError):RuntimeConfig.from_env()

    def test_payload_contract_and_full_assistant_tool_history(self):
        p=self.provider();b=p.parse(self.reply());history=[];p.feedback(history,b,[{'finished':True}])
        body=json.loads(p.prepare('system',history,4096))
        self.assertEqual(body['n'],1);self.assertIs(body['store'],False)
        self.assertEqual(body['max_completion_tokens'],4096)
        self.assertEqual(body['messages'][1]['reasoning_content'],'preserved reasoning')
        self.assertEqual(body['messages'][2]['tool_call_id'],'fixture-call')

    def test_usage_or_incomplete_failure_never_executes_a_partial_edit(self):
        p=self.provider();reply=self.reply({})
        self.assertIsNotNone(p.parse(reply).error)
        reply=self.reply();reply['choices'][0]['finish_reason']='length'
        self.assertIsNotNone(p.parse(reply).error)

    def test_confirmed_envelope_parameter_error_is_tool_feedback_not_transport_failure(self):
        p=self.provider();reply=self.reply()
        reply['choices'][0]['message']['tool_calls'][0]['function']={
            'name':'read_file','arguments':json.dumps({'path':5})}
        batch=p.parse(reply)
        self.assertIsNone(batch.error)
        self.assertTrue(batch.calls[0].error)
        self.assertIsNone(batch.calls[0].decision)
        history=[];p.feedback(history,batch,[{'ok':False,'error':batch.calls[0].error}])
        body=json.loads(p.prepare('system',history,4096))
        self.assertEqual(body['messages'][-1]['role'],'tool')

    def test_platform_ledger_has_no_one_yuan_gate_and_no_fake_cny_total(self):
        from src.platform_usage import PlatformLedger
        ledger=PlatformLedger(self.root/'usage.json')
        ident=ledger.reserve('organizer','case1',1000000,16000,0,0,'platform')
        ledger.settle(ident,{'prompt_tokens':1000000,'completion_tokens':100})
        self.assertIsNone(ledger.summary()['cost_cny'])
        self.assertEqual(ledger.summary()['attempts'],1)
        self.assertTrue(ledger.preview('organizer','case1',1000000,16000,0,0,'platform')['fits'])

    def test_platform_errors_cannot_be_automatically_retried(self):
        from src.providers import TransportError
        p=self.provider()
        with patch('src.providers.Provider.complete_prepared',side_effect=TransportError('model_http_502')):
            with self.assertRaises(TransportError) as raised:p.complete_prepared(p.prepare('s',[],4096))
        self.assertFalse(raised.exception.recoverable)

    def workspace(self):
        for name in ('input','work/repo/input','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'hosted-fixture','platform':{'target_arch':'arm64'}}))
        (self.root/'input/initial-build.log').write_bytes(b'value.c:1: error: bad value\n')
        (self.root/'work/repo/input/value.c').write_bytes(b'int value = 1;\n')

    def test_main_routes_platform_without_personal_money_and_reports_http_failure(self):
        from src.main import main
        from src.providers import TransportError
        self.workspace();env={**self.env,'BB_WORKSPACE':str(self.root),'BB_AGENT_MAX_CNY':'0'}
        with patch.dict(os.environ,env,clear=True),patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch('src.providers.Provider.complete_prepared',side_effect=TransportError('model_http_502')) as request:
            self.assertEqual(main(),1)
        self.assertEqual(request.call_count,1)
        result=json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(result['status'],'failed')
        usage=json.loads((self.root/'output/runtime-state/platform-usage.json').read_text())
        self.assertEqual(len(usage['records']),1)
        self.assertFalse((self.root/'output/runtime-state/budget-ledger.json').exists())

    def test_main_success_and_no_source_execution(self):
        from src.main import main
        from src.hosted_provider import HostedProvider
        self.workspace();envelope=self.reply()
        def complete(provider,body):return provider.parse(envelope)
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch.object(HostedProvider,'complete_prepared',complete),patch('subprocess.Popen',side_effect=AssertionError('No builds in formal mode')):
            self.assertEqual(main(),0)
        self.assertEqual(json.loads((self.root/'output/agent-result.json').read_text())['status'],'completed')
        report=json.loads((self.root/'output/runtime-state/run-report.json').read_text())
        self.assertFalse(report['repair_guards_enabled'])
        self.assertEqual(report['delivery_profile'],'reference_direct_delivery')
        self.assertEqual(report['agent_version'],__version__)

    def test_release_manifest_entrypoint_freezes_profile_on_hosted_start(self):
        from importlib import import_module
        from src.hosted_provider import HostedProvider

        manifest=(Path(__file__).parents[2]/'agent.yaml').read_text(encoding='utf-8')
        self.assertIn('version: "0.6.1+diag.1"',manifest)
        self.assertIn('- "src.release_061"',manifest)
        self.workspace()
        env={**self.env,'BB_WORKSPACE':str(self.root),'BB_AGENT_JOINT_DELIVERY_PROJECTION':'0',
             'BB_AGENT_DECISION_EVIDENCE_SELECTION':'1'}
        def complete(provider,body):
            return provider.parse(self.reply())
        with patch.dict(os.environ,env,clear=True),patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch.object(HostedProvider,'complete_prepared',complete),patch('subprocess.Popen',side_effect=AssertionError('No builds in formal mode')):
            self.assertEqual(import_module('src.release_061').main(),0)
            self.assertEqual(os.environ['BB_AGENT_DECISION_EVIDENCE_SELECTION'],'0')
        runtime=self.root/'output/runtime-state'
        report=json.loads((runtime/'run-report.json').read_text())
        self.assertEqual(report['agent_version'],'0.6.1+diag.1')
        self.assertTrue(report['joint_delivery_projection']['enabled'])
        self.assertNotIn('decision_evidence_selection',report)

    def test_release_diagnoses_incomplete_hosted_injection_without_values(self):
        from src.release_061 import main

        self.workspace()
        captured = StringIO()
        marker = 'private-fixture-value'
        env = {'BB_WORKSPACE':str(self.root), 'BB_MODEL_BASE_URL':'https://'+marker+'.invalid'}
        with patch.dict(os.environ,env,clear=True), redirect_stdout(captured):
            self.assertEqual(main(),1)
        output = captured.getvalue()
        events = [json.loads(line) for line in output.splitlines() if line.startswith('{')]
        self.assertNotIn(marker,output)
        self.assertTrue(any(row.get('phase')=='hosted_configuration' and row.get('code')=='hosted_configuration_incomplete' for row in events))
        self.assertTrue(any(row.get('phase')=='exit' and row.get('exit_code')==1 for row in events))

    def test_release_diagnoses_original_and_reporting_exceptions_without_raw_text(self):
        from src.release_061 import main

        self.workspace()
        captured = StringIO()
        marker = 'private-fixture-value'
        env = {**self.env, 'BB_WORKSPACE':str(self.root)}
        with patch.dict(os.environ,env,clear=True), redirect_stdout(captured), \
                patch('src.runtime_config.RuntimeConfig.from_env',side_effect=OSError(errno.EACCES,marker)), \
                patch('src.common.write_json',side_effect=PermissionError(errno.EPERM,marker)):
            self.assertEqual(main(),1)
        output = captured.getvalue()
        events = [json.loads(line) for line in output.splitlines() if line.startswith('{')]
        self.assertNotIn(marker,output)
        self.assertTrue(any(row.get('phase')=='hosted_configuration' and row.get('errno')==errno.EACCES for row in events))
        self.assertTrue(any(row.get('phase')=='failure_receipt' and row.get('errno')==errno.EPERM for row in events))

    def test_invalid_message_is_a_failed_batch_without_parser_exception(self):
        reply=self.reply();reply['choices'][0]['message']=None
        self.assertIsNotNone(self.provider().parse(reply).error)

    def test_orphan_tool_history_is_rejected_before_http(self):
        with self.assertRaises(ValueError):self.provider().prepare('s',[{'role':'tool','tool_call_id':'unknown','content':'{}'}],4096)

    def test_restored_history_rejects_reused_response_call_id(self):
        p=self.provider();batch=p.parse(self.reply());history=[];p.feedback(history,batch,[{'finished':True}])
        restarted=self.provider();restarted.prepare('s',history,4096)
        self.assertIsNotNone(restarted.parse(self.reply()).error)

    def test_explicit_model_timeout_reaches_the_transport(self):
        from src.main import main
        from src.hosted_provider import HostedProvider
        self.workspace();seen=[];reply=self.reply()
        def complete(provider,body):
            seen.append(provider.timeout);return provider.parse(reply)
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root),'BB_AGENT_MODEL_TIMEOUT':'7'},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()),patch.object(HostedProvider,'complete_prepared',complete):
            self.assertEqual(main(),0)
        self.assertLessEqual(seen[0],7)

    def test_hosted_transport_allows_official_response_delivery_margin(self):
        from contextlib import contextmanager
        from src.hosted_provider import HostedProvider
        with patch.dict(os.environ,self.env,clear=True):cfg=RuntimeConfig.from_env()
        guards=[]
        class Guard:
            @contextmanager
            def guard(self,cap):
                guards.append(cap);yield
        provider=HostedProvider(self.env,tool_specs=specs(),deadline=Guard(),timeout=cfg.model_timeout)
        with patch('src.providers.Provider.complete_prepared',return_value='terminal-response'):
            self.assertEqual(provider.complete_prepared(b'{}'),'terminal-response')
        self.assertEqual(guards,[620])

    def test_deadline_preserves_report_usage_and_safe_console_progress(self):
        import io
        from contextlib import redirect_stdout
        from src.main import main
        from src.deadline import DeadlineExpired
        self.workspace();console=io.StringIO()
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch('src.providers.Provider.complete_prepared',side_effect=DeadlineExpired('agent_or_model_deadline_exceeded')), \
                redirect_stdout(console):
            self.assertEqual(main(),1)
        self.assertTrue((self.root/'output/runtime-state/run-report.json').is_file(),
                        'A timed-out model request must retain its diagnostic report')
        report=json.loads((self.root/'output/runtime-state/run-report.json').read_text())
        self.assertEqual(report['termination']['kind'],'deadline_exceeded')
        self.assertEqual(report['http_attempts'],1)
        self.assertEqual(report['global_budget']['unknown_attempts'],1)
        self.assertEqual(report['global_budget']['attempts'],1)
        self.assertEqual(report['target_validation'],'not_run')
        result=json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(result['status'],'failed')
        self.assertIn('deadline_exceeded',result['message'])
        text=console.getvalue()
        self.assertIn('model_request_started',text)
        self.assertIn('deadline_exceeded',text)
        self.assertIn('author',text)
        self.assertNotIn('synthetic-platform-token',text)
        self.assertNotIn('int value',text)

    @unittest.skipUnless(hasattr(__import__('signal'),'setitimer'),'requires POSIX timer')
    def test_real_model_deadline_is_finalized_without_retry(self):
        import time
        import threading
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        from src.main import main
        self.workspace();received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']));received.append(1)
                time.sleep(2)
                try:self.send_response(503);self.end_headers()
                except OSError:pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        env={**self.env,'BB_WORKSPACE':str(self.root),
             'BB_MODEL_BASE_URL':'http://127.0.0.1:'+str(server.server_port)+'/v1',
             'BB_AGENT_MAX_SECONDS':'30','BB_AGENT_MODEL_TIMEOUT':'1'}
        try:
            with patch.dict(os.environ,env,clear=True),patch('src.main.ENTRY_STARTED',time.monotonic()):
                self.assertEqual(main(),1)
            report=json.loads((self.root/'output/runtime-state/run-report.json').read_text())
            self.assertEqual(report['termination']['kind'],'deadline_exceeded')
            self.assertEqual(len(received),1)
            self.assertEqual(report['global_budget']['unknown_attempts'],1)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)

    def test_hosted_tool_failure_console_identifies_reason_without_source_or_path(self):
        import io
        from contextlib import redirect_stdout
        from src.main import main
        from src.hosted_provider import HostedProvider
        self.workspace();console=io.StringIO();sent=[]
        def complete(provider,body):
            sent.append(body);reply=self.reply()
            call=reply['choices'][0]['message']['tool_calls'][0]
            call['id']='diagnostic-call-'+str(len(sent))
            if len(sent)==1:
                call['function']={'name':'read_file','arguments':json.dumps({'path':'input/private-fragment-DoNotLog.c'})}
            return provider.parse(reply)
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch.object(HostedProvider,'complete_prepared',complete),redirect_stdout(console):
            self.assertEqual(main(),0)
        rows=[json.loads(line) for line in console.getvalue().splitlines() if line.startswith('{')]
        failures=[row for row in rows if row.get('event')=='tool_result' and row.get('ok') is False]
        self.assertEqual(len(failures),1)
        self.assertEqual(failures[0]['error_code'],'source_file_not_found')
        self.assertNotIn('private-fragment',console.getvalue())
        self.assertNotIn('synthetic-platform-token',console.getvalue())


if __name__=='__main__':unittest.main()
