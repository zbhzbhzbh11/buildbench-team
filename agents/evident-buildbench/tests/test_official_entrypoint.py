"""Actual entrypoint subprocesses; local synthetic Chat service, no paid requests."""
import hashlib
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from src.provider import provider_from_environment

SECRET='synthetic-official-token-do-not-log'
AGENT=pathlib.Path(__file__).resolve().parents[1]


class OfficialEntrypoint(unittest.TestCase):
    def test_visible_receipt_distinguishes_first_request_502(self):
        process,receipt=self.run_entry('502')
        self.assertNotEqual(process.returncode,0)
        for value in ('HTTP 502','model_requests=1','model_successes=0','failed_request=1','request_phase=initial'):
            self.assertIn(value,receipt['message'])
            self.assertIn(value,process.stdout)
        self.assertEqual(len(self.observed),1)

    def test_visible_receipt_distinguishes_continuation_502(self):
        process,receipt=self.run_entry('late502')
        self.assertNotEqual(process.returncode,0)
        for value in ('HTTP 502','model_requests=3','model_successes=2','failed_request=3','request_phase=continuation'):
            self.assertIn(value,receipt['message'])
            self.assertIn(value,process.stdout)
        self.assertEqual(len(self.observed),3)
        self.assertEqual(receipt['modified_paths'],['source'])
        diagnostics=[json.loads(line.split(' ',1)[1]) for line in process.stdout.splitlines()
                     if line.startswith('[model-diagnostic] ')]
        self.assertEqual([entry['http_call'] for entry in diagnostics],[1,2,3])
        self.assertEqual([entry['status'] for entry in diagnostics],['completed','completed','failed'])
        self.assertEqual(diagnostics[-1]['http_error_diagnostic']['code'],'upstream_incomplete_response')
        self.assertEqual(diagnostics[-1]['request_phase'],'continuation')
        self.assertEqual(diagnostics[0]['response_message']['tools'][0]['name'],'get_file_content_tool')
        self.assertEqual(diagnostics[1]['response_message']['tools'][0]['name'],'modify_file_tool')

    def test_actual_entry_preserves_safe_http_failure_code(self):
        process,receipt=self.run_entry('401')
        self.assertNotEqual(process.returncode,0);self.assertEqual(len(self.observed),1)
        self.assertIn('hosted_http_error',receipt['message'])
        self.assertIn('HTTP 401',receipt['message'])
        details=json.loads((self.root/'output/case-result.json').read_text())
        self.assertEqual(details['stop_reason'],'hosted_http_error')
        self.assertEqual(details['model_access']['last_error']['http_status'],401)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)
        for name in ['input','work/repo','output']:(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'fixture','platform':{'source_arch':'amd64','target_arch':'arm64'}}))
        (self.root/'input/initial-build.log').write_text('error: synthetic\n')
        (self.root/'work/repo/source').write_text('before\n')
        (self.root/'token').write_text(SECRET)
        self.observed=[];observed=self.observed;self.behavior='success';self.personal_connects=[]
        owner=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_CONNECT(self):
                owner.personal_connects.append(self.path);self.send_error(403)
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));observed.append(body);turn=len(observed)
                if owner.behavior in ('401','429','502') or owner.behavior in ('partial','late502') and turn==3:
                    self.send_response(429 if owner.behavior=='partial' else 502 if owner.behavior=='late502' else int(owner.behavior))
                    error=json.dumps({'error':{'code':'upstream_incomplete_response','message':SECRET}}).encode()
                    self.send_header('Content-Length',str(len(error)));self.end_headers();self.wfile.write(error);return
                if owner.behavior=='timeout':time.sleep(.6)
                if turn==1:name,args='get_file_content_tool',{'file_path':'source'}
                elif turn==2:name,args='modify_file_tool',{'file_path':'source','expected_hash':hashlib.sha256(b'before\n').hexdigest(),'new_content':'after\n'}
                else:name,args='finish',{'summary':'synthetic candidate; independent build unverified'}
                result={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':'synthetic',
                        'tool_calls':[{'id':'call-'+str(turn),'type':'function','function':{'name':name,'arguments':json.dumps(args)}}]}}],
                        'usage':{'prompt_tokens':10,'completion_tokens':5}}
                raw=json.dumps(result).encode();self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers()
                try:self.wfile.write(raw)
                except (BrokenPipeError,ConnectionResetError):pass
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)

    def run_entry(self,behavior='success',injected=True):
        self.behavior=behavior
        config=self.root/'run.json';config.write_text(json.dumps({'mode':'competition','agent_timeout_seconds':3,'model_timeout_seconds':.15 if behavior=='timeout' else 2}))
        env={k:v for k,v in os.environ.items() if not k.startswith(('BB_MODEL_','EVIDENT_','DEEPSEEK_','LONGCAT_'))}
        env.update(BB_WORKSPACE=str(self.root),DEEPSEEK_API_KEY='synthetic-private-token',EVIDENT_LEDGER=str(self.root/'personal-ledger'))
        proxy='http://127.0.0.1:%d'%self.server.server_port
        env.update(HTTPS_PROXY=proxy,https_proxy=proxy,HTTP_PROXY=proxy,http_proxy=proxy)
        if injected:env.update(BB_MODEL_BASE_URL='http://127.0.0.1:%d/v1'%self.server.server_port,BB_MODEL_NAME='literal-official-alias',BB_MODEL_TOKEN_FILE=str(self.root/'token'))
        result=subprocess.run([sys.executable,'-B','-m','src.main','--run-config',str(config)],cwd=AGENT,env=env,capture_output=True,text=True,timeout=8)
        leaked=result.stdout+result.stderr+''.join(p.read_text() for p in (self.root/'output').rglob('*') if p.is_file())
        self.assertNotIn(SECRET,leaked);self.assertNotIn('synthetic-private-token',leaked)
        self.assertFalse((self.root/'personal-ledger').exists());self.assertFalse((self.root/'output/model-ledger.json').exists())
        self.assertEqual(self.personal_connects,[])
        return result,json.loads((self.root/'output/agent-result.json').read_text())

    def test_actual_entry_success_preserves_three_round_tool_history(self):
        result,receipt=self.run_entry();self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(receipt['status'],'completed')
        self.assertEqual((self.root/'work/repo/source').read_text(),'after\n');self.assertEqual(len(self.observed),3)
        details=json.loads((self.root/'output/case-result.json').read_text());self.assertEqual(details['build_status'],'unverified')
        self.assertLess(details['agent_wall_seconds'],3)
        for body in self.observed:
            calls=[];outputs=[]
            for msg in body['messages']:
                if msg['role']=='assistant':calls += [c['id'] for c in msg.get('tool_calls',[])]
                if msg['role']=='tool':outputs.append(msg['tool_call_id'])
            self.assertEqual(calls,outputs);self.assertEqual(body['model'],'literal-official-alias')

    def test_actual_entry_accepts_published_starter_task_layout(self):
        (self.root/'input/case.json').unlink()
        (self.root/'input/task.json').write_text(json.dumps({'schema_version':'0.1','case_id':'fixture'}))
        (self.root/'work/repo/manifest.json').write_text(json.dumps({'schema_version':'1.0','case_id':'fixture-asset','package_type':'rpm',
            'build':{'architecture':'x86_64','recipe':'source'},'patch_policy':{'allowed_paths':['source'],'forbidden_paths':['manifest.json','config/**']}}))
        result,receipt=self.run_entry();self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(receipt['modified_paths'],['source']);self.assertEqual(len(self.observed),3)

    def test_actual_entry_401_and_429_stop_after_one_request(self):
        for code in ['401','429']:
            with self.subTest(code=code):
                self.observed.clear();result,receipt=self.run_entry(code)
                self.assertNotEqual(result.returncode,0);self.assertEqual(receipt['status'],'failed');self.assertEqual(len(self.observed),1)
                self.assertEqual((self.root/'work/repo/source').read_text(),'before\n')

    def test_actual_entry_timeout_stops_without_retry(self):
        start=time.monotonic();result,receipt=self.run_entry('timeout')
        self.assertLess(time.monotonic()-start,2);self.assertNotEqual(result.returncode,0)
        self.assertEqual(receipt['status'],'failed');self.assertEqual(len(self.observed),1)

    def test_actual_entry_keeps_completed_edit_when_later_request_fails(self):
        result,receipt=self.run_entry('partial');self.assertNotEqual(result.returncode,0)
        self.assertEqual(receipt['status'],'failed');self.assertEqual(len(self.observed),3)
        self.assertEqual((self.root/'work/repo/source').read_text(),'after\n');self.assertEqual(receipt['modified_paths'],['source'])

    def test_formal_entry_without_injection_fails_before_personal_access(self):
        result,receipt=self.run_entry(injected=False);self.assertNotEqual(result.returncode,0)
        self.assertEqual(receipt['status'],'failed');self.assertEqual(len(self.observed),0)

    def test_factory_requires_explicit_development_and_accepts_deadline(self):
        env={'DEEPSEEK_API_KEY':'synthetic'}
        with self.assertRaisesRegex(ValueError,'hosted_configuration_required'):
            provider_from_environment(None,self.root/'trace',env)
        provider=provider_from_environment(None,self.root/'trace',env,mode='development',deadline=None)
        self.assertEqual(provider.model,'deepseek-flash')

    def test_deadline_caps_requests_at_600_and_remaining_agent_time(self):
        from src.deadline import Deadline,DeadlineExpired
        clock=[100.0];deadline=Deadline(1200,clock=lambda:clock[0]);self.assertEqual(deadline.remaining(600),600)
        clock[0]=1250;self.assertEqual(deadline.remaining(600),50)
        clock[0]=1301
        with self.assertRaises(DeadlineExpired):deadline.remaining(600)

    def test_entry_deadline_includes_initialization_and_tool_time(self):
        from src.main import main
        config=self.root/'short.json';config.write_text(json.dumps({'agent_timeout_seconds':.05}))
        env={'BB_WORKSPACE':str(self.root),'BB_MODEL_BASE_URL':'http://127.0.0.1:%d/v1'%self.server.server_port,
             'BB_MODEL_NAME':'literal-official-alias','BB_MODEL_TOKEN_FILE':str(self.root/'token')}
        for target in ['src.main.CaseContext.load','src.main.AutoRepairClient.run']:
            with self.subTest(target=target),patch.dict(os.environ,env,clear=True),patch(target,side_effect=lambda *a,**k:time.sleep(.5)):
                start=time.monotonic();self.assertNotEqual(main(['--run-config',str(config)]),0)
                self.assertLess(time.monotonic()-start,.4)

