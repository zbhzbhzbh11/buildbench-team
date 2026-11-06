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


def run(output, *, recipe_review=False, candidate_progress=False):
    root=Path(output).resolve()
    if root.exists():raise ValueError('preserve_previous_smoke_output')
    for name in ('input','work/repo/input','output'):(root/name).mkdir(parents=True)
    (root/'input/task.json').write_text(json.dumps({'case_id':'synthetic-hosted-fixture'}))
    (root/'work/repo/manifest.json').write_text(json.dumps({'package_type':'deb','build':{'architecture':'amd64'},
        'patch_policy':{'allowed_paths':['input/**'],'forbidden_paths':['manifest.json','config/**']}}))
    path = 'input/Makefile' if recipe_review else 'input/value.c'
    old, new = ('CC = cc', 'CC ?= cc') if recipe_review else ('int value = 1;', 'int value = 2;')
    (root/'work/repo'/path).write_bytes((old+'\n').encode())
    log = b'value.c:1: error: synthetic incomplete context\n'
    if recipe_review:
        log += b'progress 25%\rprogress 50%\n'
    (root/'input/initial-build.log').write_bytes(log)
    steps = [
        ('read_file', {'path': path}, 'loopback-read'),
        ('apply_edits', {'edits': [{'kind': 'edit', 'path': path,
            'old_text': old, 'new_text': new, 'reason': 'Apply the synthetic repair using observed source.'}]},
         'loopback-edit'),
    ]
    if recipe_review:
        steps.append(('read_file', {'path': path}, 'loopback-review'))
    steps.append(('finish', {}, 'loopback-finish'))
    if candidate_progress:
        background = []
        for index in range(12):
            name = f'input/notes-{index}.txt'
            (root/'work/repo'/name).write_text(f'Independent background note {index}')
            background.append(('read_file', {'path': name}, f'loopback-note-{index}'))
        stale = {**steps[1][1]['edits'][0], 'expected_sha256': 'a'*64}
        steps = [*background, steps[0], ('apply_edits', {'edits': [stale]}, 'loopback-stale'),
                 ('read_file', {'path': path}, 'loopback-recovery'), *steps[1:]]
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
                    expected=steps[len(received)-1][2]
                    assert assistants[-1]['tool_calls'][0]['id']==outputs[-1]['tool_call_id']==expected
                    assert assistants[-1]['reasoning_content']=='synthetic reasoning'
                names = {tool['function']['name'] for tool in body['tools']}
                if recipe_review and len(received) == 2:
                    assert names == {'read_file', 'read_lines', 'read_context'}
                if recipe_review and len(received) == 3:
                    assert names == {'finish'}
                if candidate_progress and len(received) == 12:
                    assert 'read_file' in names and 'list_files' not in names
                if candidate_progress and len(received) == 14:
                    assert names == {'read_file', 'read_lines', 'read_context', 'finish'}
                if candidate_progress and len(received) == 15:
                    assert names == {'apply_edits', 'finish'}
                name,args,ident=steps[len(received)]
                received.append(body)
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
    if recipe_review or candidate_progress:
        env['BB_AGENT_MAX_ATTEMPTS'] = str(len(steps))
    try:
        result=subprocess.run([sys.executable,'-B','-m','src.main'],cwd=Path(__file__).resolve().parents[1]/'agent',
            env=env,capture_output=True,timeout=40)
        (root/'entrypoint-console.log').write_bytes(result.stdout+result.stderr)
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
    receipt=json.loads((root/'output/agent-result.json').read_text())
    usage=json.loads((root/'output/runtime-state/platform-usage.json').read_text())
    passed=(result.returncode==0 and receipt['status']=='completed' and len(received)==len(steps) and not errors
            and (root/'work/repo'/path).read_bytes()==(new+'\n').encode())
    if (root/'output/runtime-state/budget-ledger.json').exists():passed=False
    if candidate_progress:
        report = json.loads((root/'output/runtime-state/run-report.json').read_text())
        progress = report['candidate_progress']
        passed = (passed and progress['focus_started_at'] == 13
                  and progress['first_legal_edit_request'] == 16 and progress['recoveries_resolved'] == 1)
    summary={'status':'passed' if passed else 'failed','external_model_api_calls':0,'loopback_http_requests':len(received),
        'entrypoint_exit':result.returncode,'usage_records':len(usage['records']),'official_smoke':False,
        'personal_money_ledger_created':False,'server_errors':errors}
    (root/'smoke-result.json').write_text(json.dumps(summary,indent=2))
    if not passed:raise ValueError('hosted_loopback_smoke_failed')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--recipe-review', action='store_true')
    modes.add_argument('--candidate-progress', action='store_true')
    args=p.parse_args()
    print(json.dumps(run(args.output, recipe_review=args.recipe_review,
                         candidate_progress=args.candidate_progress)))
