import json, os, pathlib
from .case_adapter import CaseContext
from .controller import AutoRepairClient
from .budget import Ledger
from .provider import provider_from_environment

def main():
    root=pathlib.Path(os.environ.get('BB_WORKSPACE','/workspace'))
    try:
        ctx=CaseContext.load(root)
        hosted=any(key in os.environ for key in ('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE'))
        ledger=None if hosted else Ledger(os.environ.get('EVIDENT_LEDGER',str(ctx.output/'model-ledger.json')),limit=os.environ.get('EVIDENT_BUDGET_LIMIT_CNY','30'))
        provider=provider_from_environment(ledger,ctx.output/'wire')
        result=AutoRepairClient(ctx,provider).run()
        if hosted:result['model_access']=provider.summary()
        else:result['budget']=ledger.summary()
        (ctx.output/'case-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        completed=result['model_status'] in ('completed','build_verified')
        protocol={'schema_version':'0.1','status':'completed' if completed else 'failed','message':result['model_status']+': '+result['stop_reason'],
                  'modified_paths':result['changed_paths']}
        (ctx.output/'agent-result.json').write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(protocol['message']);return 0 if completed else 1
    except Exception as e:
        print('Agent stopped: '+type(e).__name__);return 1
if __name__=='__main__':raise SystemExit(main())
