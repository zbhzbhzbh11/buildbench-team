import time
_ENTRY_STARTED = time.monotonic()
import json, os, pathlib, sys
from .runtime import TimeBudget, supervise

# Only application-defined codes are diagnostic text; never echo exception data,
# provider URLs, credentials, JSON contents or arbitrary filesystem paths.
SAFE_REASONS=frozenset('''invalid_mode invalid_workspace_path workspace_symlink
missing_case_or_task missing_initial_log invalid_input_json invalid_input_object
invalid_case_id unsupported_task_schema invalid_task_paths unsupported_architecture
initial_log_empty official_configuration_missing official_base_url_invalid
official_credential_unreadable official_credential_invalid
runtime_limit_must_be_positive_and_at_most_1200 invalid_request_timeout'''.split())

def report_failure(root,stage,exc):
    message=str(exc)
    reason=message if message in SAFE_REASONS else ('filesystem_error' if isinstance(exc,OSError) else 'unexpected_error')
    data={'schema_version':'0.1','status':'failed','failure_stage':stage,
          'error_type':type(exc).__name__,'reason':reason}
    print('Agent stopped: '+data['error_type']+' stage='+stage+' reason='+reason,flush=True)
    try:
        root=root.resolve(strict=True);output=root/'output';dest=output/'startup-error.json'
        if (output.is_symlink() or not output.is_dir() or
                not output.resolve().is_relative_to(root) or dest.is_symlink()):return
        if dest.exists() and (not dest.is_file() or dest.stat().st_nlink>1):return
        dest.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    except Exception:
        pass  # Reporting failure must preserve the original nonzero exit.

def main():
    root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
    stage='runtime_initialization'
    try:
        budget=TimeBudget.from_environment(started=_ENTRY_STARTED)
        command=[sys.executable,'-B','-c',
                 'import sys; from src.main import run_worker; raise SystemExit(run_worker(float(sys.argv[1]), float(sys.argv[2])))',
                 str(budget.started),str(budget.total)]
        stage='worker_supervision'
        return supervise(command,root/'output',budget)
    except Exception as e:
        report_failure(root,stage,e);return 1

def run_worker(started=None,total=None,*,mode='competition',feedback_backend=None,round_budget=None,max_builds=3):
    # Deferred imports and initialization consume the same entrypoint budget.
    root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
    stage='dependency_loading'
    try:
        from .case_adapter import CaseContext
        from .controller import AutoRepairClient
        from .budget import Ledger
        from .provider import provider_from_environment
        stage='runtime_initialization'
        budget=round_budget or (TimeBudget.from_environment(started=started) if total is None else TimeBudget(total,started))
        stage='input_loading'
        ctx=CaseContext.load(root,mode=mode)
        stage='ledger_initialization'
        ledger=Ledger(os.environ.get('EVIDENT_LEDGER',str(ctx.output/'model-ledger.json')),limit=30)
        stage='model_initialization'
        provider=provider_from_environment(ledger,ctx.output/'wire')
        stage='controller_initialization'
        client=AutoRepairClient(ctx,provider,time_budget=budget,feedback_backend=feedback_backend,max_builds=max_builds)
        if feedback_backend is not None and hasattr(feedback_backend,'initial_feedback'):
            client.state.update_feedback(feedback_backend.initial_feedback(client.initial_hash),client.initial_hash)
        stage='repair_execution'
        result=client.run();result['budget']=ledger.summary()
        stage='result_writing'
        (ctx.output/'case-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if result['model_status']=='model_error':
            print('Agent stopped: '+result['stop_reason']);return 1
        protocol={'schema_version':'0.1','status':'completed','message':result['model_status']+': '+result['stop_reason'],
                  'modified_paths':result['changed_paths']}
        (ctx.output/'agent-result.json').write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(protocol['message']);return 0
    except Exception as e:
        report_failure(root,stage,e);return 1
if __name__=='__main__':raise SystemExit(main())
