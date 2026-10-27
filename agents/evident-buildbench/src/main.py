import time
_ENTRY_STARTED = time.monotonic()
import json, os, pathlib, sys
from .runtime import TimeBudget, supervise

def main():
    try:
        budget=TimeBudget.from_environment(started=_ENTRY_STARTED)
        command=[sys.executable,'-B','-c',
                 'import sys; from src.main import run_worker; raise SystemExit(run_worker(float(sys.argv[1]), float(sys.argv[2])))',
                 str(budget.started),str(budget.total)]
        root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
        return supervise(command,root/'output',budget)
    except Exception as e:
        print('Agent stopped: '+type(e).__name__);return 1

def run_worker(started=None,total=None,*,mode='competition',feedback_backend=None,round_budget=None,max_builds=3):
    # Deferred imports and initialization consume the same entrypoint budget.
    from .case_adapter import CaseContext
    from .controller import AutoRepairClient
    from .budget import Ledger
    from .provider import provider_from_environment
    root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
    stage='workspace_initialization'
    try:
        budget=round_budget or (TimeBudget.from_environment(started=started) if total is None else TimeBudget(total,started))
        ctx=CaseContext.load(root,mode=mode)
        ledger=Ledger(os.environ.get('EVIDENT_LEDGER',str(ctx.output/'model-ledger.json')),limit=30)
        stage='model_initialization'
        provider=provider_from_environment(ledger,ctx.output/'wire')
        if hasattr(provider,'input_format'):provider.input_format=ctx.input_format
        stage='agent_execution'
        client=AutoRepairClient(ctx,provider,time_budget=budget,feedback_backend=feedback_backend,max_builds=max_builds)
        if ctx.input_format=='task.json':
            from .workspace_files import OfficialWorkspaceFiles
            client.files=OfficialWorkspaceFiles(ctx.repo,quilt_policy=client.files.quilt_policy)
        if feedback_backend is not None and hasattr(feedback_backend,'initial_feedback'):
            client.state.update_feedback(feedback_backend.initial_feedback(client.initial_hash),client.initial_hash)
        result=client.run();result['budget']=ledger.summary()
        (ctx.output/'case-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if result['model_status']=='model_error':
            print('Agent stopped: '+result['stop_reason']);return 1
        protocol={'schema_version':'0.1','status':'completed','message':result['model_status']+': '+result['stop_reason'],
                  'modified_paths':result['changed_paths']}
        (ctx.output/'agent-result.json').write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(protocol['message']);return 0
    except Exception as e:
        if os.environ.get('EVIDENT_PROVIDER')=='official' or any(name in os.environ for name in (
                'BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE')):
            fact={'stage':stage,'error_type':type(e).__name__}
            if e.args and e.args[0] in ('official_configuration_missing','official_base_url_invalid',
                    'official_credential_unreadable','official_credential_invalid',
                    'missing_case_or_task','invalid_task_paths','unsupported_task_schema','invalid_input_json',
                    'invalid_workspace_path','invalid_input_object','workspace_symlink','missing_initial_log',
                    'invalid_case_id','initial_log_empty','unsupported_architecture'):
                fact['code']=e.args[0]
            print('Agent stopped: '+json.dumps(fact))
        else:
            print('Agent stopped: '+type(e).__name__)
        return 1
if __name__=='__main__':raise SystemExit(main())
