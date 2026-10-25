"""Production entrypoints and tools; only the external HTTP response is synthetic."""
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

from src.main import run_worker
from test_official_provider import chat


FIXTURE_SITE = r'''
import json,os,pathlib,sys,time,urllib.request,urllib.error
root=pathlib.Path(os.environ['BB_WORKSPACE'])
def offline_audit(event,args):
    if event in ('socket.connect','socket.getaddrinfo'):
        with (root/'output/fixture-network-attempts.jsonl').open('a') as f:f.write(event+'\n')
        raise RuntimeError('fixture forbids real network')
sys.addaudithook(offline_audit)
def reply(name,args,identifier):
    return {'model':'injected-official-alias','choices':[{'index':0,'finish_reason':'tool_calls','message':{
        'role':'assistant','content':None,'tool_calls':[{'type':'function','id':identifier,
        'function':{'name':name,'arguments':json.dumps(args)}}]}}],
        'usage':{'prompt_tokens':100,'completion_tokens':20}}
def completion(body,step):
    results=[json.loads(m['content']) for m in body['messages'] if m['role']=='tool']
    if step==0:return reply('get_file_content_tool',{'file_path':'README'},'read')
    if step==1:
        return reply('edit_file_tool',{'file_path':'README','version_id':results[-1]['version_id'],
            'replacements':[{'old_text':'old','new_text':'repaired'}]},'edit')
    if step==2:
        assert results[-1]['changed'] and (root/'work/repo/README').read_text()=='repaired\n'
        return reply('check_build_result',{},'check')
    assert step==3 and results[-1]['status']=='unverified'
    return reply('finish',{'summary':'synthetic candidate, independent build pending'},'finish')
class Response:
    def __init__(self,value):self.value=value
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def read(self):return json.dumps(self.value).encode()
class Opener:
    def open(self,request,timeout):
        assert request.full_url=='http://official-fixture.invalid/v1/chat/completions'
        assert request.get_header('Authorization')=='Bearer synthetic-official-token'
        body=json.loads(request.data)
        assert body['model']=='injected-official-alias' and body['store'] is False and body['n']==1
        assert body['stream'] is False and body['parallel_tool_calls'] is False
        assert 'input' not in body and 'max_output_tokens' not in body
        log=root/'output/fixture-observed.jsonl'
        step=len(log.read_text().splitlines()) if log.exists() else 0
        with log.open('a',encoding='utf-8') as f:f.write(json.dumps(body)+'\n')
        scenario=os.environ.get('OFFICIAL_FIXTURE_SCENARIO','success')
        if scenario=='timeout':time.sleep(30)
        if scenario=='http429':raise urllib.error.HTTPError(request.full_url,429,'rate limited',{},None)
        value=completion(body,step) if scenario=='success' else reply('edit_file_tool',{},'partial')
        if scenario=='length':value['choices'][0]['finish_reason']='length'
        if scenario=='refusal':value['choices'][0]['message']['refusal']='fixture refusal'
        if scenario=='missing_usage':value.pop('usage')
        return Response(value)
def build_opener(*handlers):
    assert len(handlers)==2 and isinstance(handlers[0],urllib.request.ProxyHandler)
    assert handlers[0].proxies=={}
    assert isinstance(handlers[1],urllib.request.HTTPRedirectHandler)
    assert handlers[1].redirect_request(None,None,302,'',{},'') is None
    return Opener()
urllib.request.build_opener=build_opener
'''


class OfficialIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)/'workspace'
        for name in ('input','work/repo','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'offline-official-fixture',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}}),encoding='utf-8')
        (self.root/'input/initial-build.log').write_bytes(b'error: old should be repaired\n')
        (self.root/'work/repo/README').write_bytes(b'old\n')
        token=self.root/'token';token.write_text('synthetic-official-token',encoding='utf-8')
        self.env={'BB_WORKSPACE':str(self.root),'BB_MODEL_BASE_URL':'http://official-fixture.invalid/v1',
                  'BB_MODEL_NAME':'injected-official-alias','BB_MODEL_TOKEN_FILE':str(token)}

    def test_worker_keeps_real_loop_local_edit_and_unverified_build_handoff(self):
        seen=[]
        class Response:
            def __init__(inner,value):inner.value=value
            def __enter__(inner):return inner
            def __exit__(inner,*args):return False
            def read(inner):return json.dumps(inner.value).encode()
        outer=self
        class Opener:
            def open(inner,request,timeout):
                body=json.loads(request.data);seen.append(body)
                outputs=[json.loads(m['content']) for m in body['messages'] if m['role']=='tool']
                if len(seen)==1:value=chat('get_file_content_tool',{'file_path':'README'},'read')
                elif len(seen)==2:value=chat('edit_file_tool',{'file_path':'README',
                    'version_id':outputs[-1]['version_id'],'replacements':[{'old_text':'old','new_text':'repaired'}]},'edit')
                elif len(seen)==3:
                    outer.assertTrue(outputs[-1]['changed']);value=chat('check_build_result',{},'check')
                else:
                    outer.assertEqual(outputs[-1]['status'],'unverified');value=chat('finish',identifier='finish')
                return Response(value)
        before={p.name:p.read_bytes() for p in (self.root/'input').iterdir()}
        with patch.dict(os.environ,self.env),patch('urllib.request.build_opener',return_value=Opener()):
            self.assertEqual(run_worker(),0)
        result=json.loads((self.root/'output/case-result.json').read_text(encoding='utf-8'))
        protocol=json.loads((self.root/'output/agent-result.json').read_text(encoding='utf-8'))
        self.assertEqual(protocol['status'],'completed');self.assertEqual(protocol['modified_paths'],['README'])
        self.assertEqual(result['build_status'],'unverified');self.assertEqual(result['build_attempts'],0)
        self.assertEqual(result['budget']['unpriced_http_calls'],4)
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'repaired\n')
        self.assertEqual(before,{p.name:p.read_bytes() for p in (self.root/'input').iterdir()})
        self.assertEqual(len(seen),4)

    def package(self):
        supplied=os.environ.get('OFFICIAL_ACCEPTANCE_PACKAGE')
        if supplied:return pathlib.Path(supplied)
        source=pathlib.Path(__file__).resolve().parents[1]
        destination=self.root.parent/'package';destination.mkdir()
        for name in ('agent.yaml','requirements.lock','README.md'):shutil.copy2(source/name,destination/name)
        shutil.copytree(source/'src',destination/'src',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        return destination

    def formal(self,scenario):
        package=self.package(); fixture=self.root.parent/'http-fixture';fixture.mkdir()
        (fixture/'sitecustomize.py').write_text(FIXTURE_SITE,encoding='utf-8')
        env={**os.environ,**self.env,'PYTHONPATH':str(fixture),'PYTHONUTF8':'1',
             'OFFICIAL_FIXTURE_SCENARIO':scenario,'EVIDENT_RUN_SECONDS':'0.8' if scenario=='timeout' else '15'}
        # Deliberate stale personal settings must not redirect official requests.
        env.update(EVIDENT_PROVIDER='novacode',NOVACODE_API_KEY='personal-key-not-for-official',NOVACODE_TIMEOUT_RETRIES='2')
        started=time.monotonic()
        run=subprocess.run([sys.executable,'-B','-m','src.main'],cwd=package,env=env,
                           capture_output=True,timeout=8)
        self.assertFalse((self.root/'output/fixture-network-attempts.jsonl').exists())
        return run,time.monotonic()-started

    def test_formal_module_entrypoint_keeps_supervisor_and_full_tool_roundtrip(self):
        run,elapsed=self.formal('success')
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'repaired\n')
        protocol=json.loads((self.root/'output/agent-result.json').read_text(encoding='utf-8'))
        self.assertEqual(protocol['status'],'completed');self.assertEqual(protocol['modified_paths'],['README'])
        self.assertEqual(len((self.root/'output/fixture-observed.jsonl').read_text().splitlines()),4)

    def test_formal_module_rejects_truncation_without_applying_partial_tool(self):
        run,_=self.formal('length')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertIn(b'response_output_limit',run.stdout)
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'old\n')
        self.assertFalse((self.root/'output/agent-result.json').exists())
        self.assertEqual(len((self.root/'output/fixture-observed.jsonl').read_text().splitlines()),1)

    def test_formal_module_model_failure_is_nonzero_and_not_completed(self):
        run,_=self.formal('http429')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertFalse((self.root/'output/agent-result.json').exists())
        self.assertEqual(len((self.root/'output/fixture-observed.jsonl').read_text().splitlines()),1)

    def test_formal_module_refusal_is_nonzero_and_does_not_edit(self):
        run,_=self.formal('refusal')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertFalse((self.root/'output/agent-result.json').exists())
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'old\n')

    def test_formal_module_missing_usage_does_not_execute_tool(self):
        run,_=self.formal('missing_usage')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertIn(b'official_usage_unconfirmed',run.stdout)
        self.assertFalse((self.root/'output/agent-result.json').exists())

    def test_formal_module_timeout_does_not_restart_transport_or_exceed_budget(self):
        run,elapsed=self.formal('timeout')
        self.assertIn(run.returncode,(0,124),run.stdout+run.stderr)
        self.assertLess(elapsed,4)
        self.assertEqual(len((self.root/'output/fixture-observed.jsonl').read_text().splitlines()),1)
        if run.returncode==124:self.assertFalse((self.root/'output/agent-result.json').exists())
        else:
            protocol=json.loads((self.root/'output/agent-result.json').read_text(encoding='utf-8'))
            self.assertIn('time_budget_exhausted',protocol['message'])


    def test_initialization_failure_reports_safe_code_and_stage(self):
        import contextlib,io
        env={**self.env,'BB_MODEL_TOKEN_FILE':str(self.root/'missing-token')}
        stream=io.StringIO()
        with patch.dict(os.environ,env),contextlib.redirect_stdout(stream):
            result=run_worker()
        self.assertEqual(result,1)
        output=stream.getvalue()
        self.assertIn('model_initialization',output)
        self.assertIn('official_credential_unreadable',output)
        self.assertNotIn(str(self.root/'missing-token'),output)
        self.assertFalse((self.root/'output/agent-result.json').exists())

if __name__=='__main__':unittest.main()
