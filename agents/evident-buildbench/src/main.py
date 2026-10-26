import time
ENTRY_STARTED=time.monotonic()
import argparse, json, math, os, pathlib, sys
from .case_adapter import CaseContext
from .controller import AutoRepairClient
from .budget import Ledger
from .deadline import Deadline
from .file_tools import inventory
from .provider import provider_from_environment

def run_config(argv):
    parser=argparse.ArgumentParser();parser.add_argument('--run-config',type=pathlib.Path)
    args=parser.parse_args(argv);config={'mode':'competition','agent_timeout_seconds':1200,'model_timeout_seconds':600,'delivery_policy':'after_delivery','knowledge_enabled':True}
    if args.run_config:
        if not args.run_config.is_file() or args.run_config.stat().st_size>65536:raise ValueError('invalid_run_config')
        supplied=json.loads(args.run_config.read_text())
        if not isinstance(supplied,dict) or not set(supplied)<=set(config):raise ValueError('invalid_run_config')
        config.update(supplied)
    if config['mode'] not in ('competition','development'):raise ValueError('invalid_mode')
    if config['delivery_policy'] not in ('synchronous_feedback','after_delivery'):raise ValueError('invalid_delivery_policy')
    if type(config['knowledge_enabled']) is not bool:raise ValueError('invalid_knowledge_enabled')
    for key in ('agent_timeout_seconds','model_timeout_seconds'):
        value=config[key]
        if type(value) not in (int,float) or not math.isfinite(value) or value<=0:raise ValueError('invalid_run_budget')
    if config['model_timeout_seconds']>600:raise ValueError('model_timeout_exceeds_contract')
    return config


def main(argv=()):
    started=ENTRY_STARTED if __name__=='__main__' else time.monotonic()
    root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
    ctx=None;client=None;provider=None;hosted=False;protocol=None;phase='run_config'
    try:
        with Deadline(1200,started=started).guard():config=run_config(argv)
        deadline=Deadline(config['agent_timeout_seconds'],started=started)
        with deadline.guard():
            phase='workspace_metadata'
            ctx=CaseContext.load(root,mode=config['mode'])
            phase='provider_configuration'
            hosted=any(key in os.environ for key in ('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE'))
            if not hosted and ctx.mode!='development':raise ValueError('hosted_configuration_required')
            ledger=None if hosted else Ledger(os.environ.get('EVIDENT_LEDGER',str(ctx.output/'model-ledger.json')),limit=os.environ.get('EVIDENT_BUDGET_LIMIT_CNY','30'))
            provider=provider_from_environment(ledger,ctx.output/'wire',mode=ctx.mode,deadline=deadline)
            if hosted:provider.timeout=config['model_timeout_seconds']
            phase='controller';client=AutoRepairClient(ctx,provider,delivery_policy=config['delivery_policy'],knowledge_enabled=config['knowledge_enabled']);result=client.run()
            if hosted:result['model_access']=provider.summary()
            else:result['budget']=ledger.summary()
            deadline.remaining()
        result.update(agent_wall_seconds=round(time.monotonic()-started,6),run_config=config,
                      timer_scope='entrypoint start through initialization, model, tools and controller; final receipt serialization follows')
        (ctx.output/'case-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        completed=result['model_status'] in ('completed','build_verified')
        message=result['model_status']+': '+result['stop_reason']
        failure=result.get('model_access',{}).get('last_error') or {}
        http_status=failure.get('http_status')
        if type(http_status) is int and 100<=http_status<=599:message+=' (HTTP '+str(http_status)+')'
        protocol={'schema_version':'0.1','status':'completed' if completed else 'failed','message':message,
                  'modified_paths':result['changed_paths']}
    except Exception as exc:
        changed=[]
        if ctx is not None and client is not None:
            final=inventory(ctx.repo);changed=sorted(n for n in set(final)|set(client.initial) if final.get(n)!=client.initial.get(n))
        protocol={'schema_version':'0.1','status':'failed','message':'Agent stopped at '+phase+': '+type(exc).__name__,'modified_paths':changed}
    if hosted and provider is not None:
        model=provider.summary()
        protocol['message']+='; model_requests='+str(model['http_calls'])+'; model_successes='+str(model['successful_calls'])
        if model['last_error']:
            protocol['message']+='; failed_request='+str(model['http_calls'])+'; request_phase='+('initial' if model['http_calls']==1 else 'continuation')
    output=root/'output'
    if output.is_dir() and not output.is_symlink() and output.resolve().parent==root.resolve():
        (output/'agent-result.json').write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        (output/'entrypoint-timing.json').write_text(json.dumps({'agent_wall_seconds':round(time.monotonic()-started,6),
            'scope':'first Python entrypoint statement through initialization, model, tools and result serialization; interpreter startup and final timing-file write/exit follow',
            'status':protocol['status']},indent=2)+'\n')
    print(protocol['message']);return 0 if protocol['status']=='completed' else 1
if __name__=='__main__':raise SystemExit(main(sys.argv[1:]))
