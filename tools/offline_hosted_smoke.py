"""Run the actual managed entrypoint against a loopback HTTP model substitute.

No external model, personal credential, actual Case or official server is used.
"""
import argparse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading


def run(output):
    root=Path(output).resolve()
    if root.exists():raise ValueError('preserve_previous_smoke_output')
    for name in ('input','work/repo/input','output'):(root/name).mkdir(parents=True)
    (root/'input/task.json').write_text(json.dumps({'case_id':'synthetic-hosted-fixture'}))
    (root/'work/repo/manifest.json').write_text(json.dumps({'package_type':'deb','build':{'architecture':'amd64'},
        'patch_policy':{'allowed_paths':['input/**'],'forbidden_paths':['manifest.json','config/**']}}))
    (root/'work/repo/input/value.c').write_bytes(b'int value = 1;\n')
    (root/'input/initial-build.log').write_bytes(b'value.c:1: error: synthetic incomplete context\n')
    token=root/'synthetic-token';token.write_text('synthetic-loopback-token')
    received=[];errors=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            try:
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert self.path=='/v1/chat/completions'
                assert self.headers.get('Authorization')=='Bearer synthetic-loopback-token'
                assert body['store'] is False and body['n']==1 and body['model']=='scripted-platform'
                assert 'max_completion_tokens' in body
                if received:
                    assistants=[x for x in body['messages'] if x['role']=='assistant']
                    outputs=[x for x in body['messages'] if x['role']=='tool']
                    expected='loopback-read' if len(received)==1 else 'loopback-edit'
                    assert assistants[-1]['tool_calls'][0]['id']==outputs[-1]['tool_call_id']==expected
                    assert assistants[-1]['reasoning_content']=='synthetic reasoning'
                received.append(body)
                steps=[
                    ('read_file',{'path':'input/value.c'},'loopback-read'),
                    ('apply_edits',{'edits':[{'kind':'edit','path':'input/value.c',
                        'old_text':'value = 1','new_text':'value = 2',
                        'reason':'Repair the synthetic constant using observed source.'}]},'loopback-edit'),
                    ('finish',{},'loopback-finish')]
                name,args,ident=steps[len(received)-1]
                reply={'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
                    'reasoning_content':'synthetic reasoning','tool_calls':[{'id':ident,'type':'function','function':{
                        'name':name,'arguments':json.dumps(args)}}]}}], 'usage':{'prompt_tokens':100,'completion_tokens':20}}
                raw=json.dumps(reply).encode();self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            except Exception as exc:
                errors.append(type(exc).__name__);self.send_error(500)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    env={k:v for k,v in os.environ.items() if not k.startswith(('BB_AGENT_','BB_MODEL_')) and k not in ('DEEPSEEK_API_KEY','LUNA_API_KEY','LONGCAT_API_KEY','OPENAI_API_KEY')}
    env.update(BB_WORKSPACE=str(root),BB_MODEL_BASE_URL='http://127.0.0.1:'+str(server.server_port)+'/v1',
               BB_MODEL_NAME='scripted-platform',BB_MODEL_TOKEN_FILE=str(token),BB_AGENT_MAX_SECONDS='30',BB_AGENT_MODEL_TIMEOUT='10',
               PYTHONDONTWRITEBYTECODE='1')
    try:
        result=subprocess.run([sys.executable,'-B','-m','src.main'],cwd=Path(__file__).resolve().parents[1]/'agent',
            env=env,capture_output=True,timeout=40)
        (root/'entrypoint-console.log').write_bytes(result.stdout+result.stderr)
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
    receipt=json.loads((root/'output/agent-result.json').read_text())
    usage=json.loads((root/'output/runtime-state/platform-usage.json').read_text())
    passed=(result.returncode==0 and receipt['status']=='completed' and len(received)==3 and not errors
            and (root/'work/repo/input/value.c').read_bytes()==b'int value = 2;\n')
    if (root/'output/runtime-state/budget-ledger.json').exists():passed=False
    summary={'status':'passed' if passed else 'failed','external_model_api_calls':0,'loopback_http_requests':len(received),
        'entrypoint_exit':result.returncode,'usage_records':len(usage['records']),'official_smoke':False,
        'personal_money_ledger_created':False,'server_errors':errors}
    (root/'smoke-result.json').write_text(json.dumps(summary,indent=2))
    if not passed:raise ValueError('hosted_loopback_smoke_failed')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    print(json.dumps(run(p.parse_args().output)))
