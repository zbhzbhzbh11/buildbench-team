"""Competition v0.1 entrypoint. Model configuration never enables build access."""
from __future__ import annotations
import time
ENTRY_STARTED=time.monotonic()
import os
from pathlib import Path
from .case_loader import Workspace
from .common import AgentError
from .budget import Ledger, CaseBudget, DEFAULT_CASE_TOKEN_LIMIT
from .direct_controller import run, specs
from .providers import Provider
from .runtime_config import RuntimeConfig
from .policy_guard import no_links


def _run_main(config=None,deadline=None,*,trace=None) -> int:
    try:
        if trace is not None:trace('workspace_open')
        workspace = Workspace.load(Path(os.environ.get('BB_WORKSPACE','/workspace')),development=False)
        if trace is not None:trace('output_open')
        no_links(workspace.root / 'output')
        output = no_links(workspace.root / 'output/runtime-state')
        output.mkdir(parents=True,exist_ok=True)
        configuration_error = None
        if config is None:
            try:
                config = RuntimeConfig.from_env()
            except AgentError as exc:
                configuration_error = str(exc)
        if trace is not None:trace('budget_setup')
        if config and config.hosted:
            from .platform_usage import PlatformLedger
            ledger=PlatformLedger(output/'platform-usage.json')
        else:
            ledger = Ledger(no_links(Path(config.ledger_path)) if config and config.ledger_path else output / 'budget-ledger.json',max_cny=config.max_cny if config else 10,
                        max_attempts=(2**63-1 if config.ledger_path else config.max_attempts) if config else 120,
                        cached_input_prices={config.provider:config.cached_input_price} if config and config.cached_input_price is not None else None)
        case_budget = CaseBudget(seconds=config.max_seconds if config else 600,
                                 token_limit=config.token_limit if config else DEFAULT_CASE_TOKEN_LIMIT,
                                 max_calls=config.max_attempts if config else 120,
                                 state_path=output / 'case-budget.json')
        if trace is not None:trace('provider_setup')
        if config and config.hosted:
            from .hosted_provider import HostedProvider
            from .hosted_delivery import delivery_specs
            provider=HostedProvider(os.environ,tool_specs=delivery_specs(specs()),deadline=deadline,timeout=config.model_timeout)
        else:
            provider = Provider(config.base_url,config.api_key,config.model,provider_id=config.provider,
                   protocol=config.protocol,mode=config.mode,parameters=config.parameters,timeout=60,
                   tool_specs=specs()) if config else None
        options = dict(max_output=config.max_output,max_attempts=config.max_attempts,
                       input_price=config.input_price,output_price=config.output_price,
                       pricing_basis=config.pricing_basis,rag_enabled=config.rag_enabled,
                       candidate_review_enabled=not config.hosted,repair_guards_enabled=not config.hosted,
                       direct_delivery=config.hosted,context_bytes=config.context_bytes,
                       decision_evidence_selection=config.decision_evidence_selection,
                       transport_retries=config.transport_retries,
                       repeated_action_limit=config.repeated_action_limit,
                       protocol_retries=config.protocol_retries,resume=config.resume) if config else {}
        if config and config.joint_delivery_projection:options['joint_delivery_projection']=True
        if trace is not None:trace('controller')
        report = run(workspace,provider,ledger,case_budget,output,**options,
                     code_commit=os.environ.get('BB_AGENT_CODE_COMMIT','unknown'))
        if trace is not None:trace('delivery',model_requests=report['http_attempts'])
        if configuration_error:
            report['termination']['code'] = configuration_error
            from .common import write_json
            write_json(output / 'run-report.json',report)
        print(report['termination']['kind']+'; target validation not run')
        if config and (config.hosted or report.get('repair_guards_enabled')) and report['termination']['kind']!='model_finished':
            from .common import write_json
            write_json(workspace.root/'output/agent-result.json',{'schema_version':'0.1','status':'failed',
                'message':report['termination']['kind']+'; model_requests='+str(report['http_attempts']),
                'modified_paths':report['candidate']['modified_paths']})
            return 1
        return 0
    except AgentError as exc:
        if config and config.hosted:raise
        if trace is not None:trace.failure(exc)
        else:print(str(exc))
        return 1
    except Exception as exc:
        if config and config.hosted:raise
        if trace is not None:trace.failure(exc)
        else:print('Agent input or execution error; no repair claimed')
        return 1


def main(*,trace=None) -> int:
    from .hosted_provider import CONFIG_KEYS
    if not any(k in os.environ for k in CONFIG_KEYS):
        if trace is None:return _run_main()
        trace('local_configuration')
        return _run_main(trace=trace)
    try:
        if trace is not None:trace('hosted_configuration',missing=[k for k in CONFIG_KEYS if k not in os.environ])
        config=RuntimeConfig.from_env()
        if trace is not None:trace('deadline_guard')
        from .deadline import Deadline
        deadline=Deadline(config.max_seconds,started=ENTRY_STARTED)
        with deadline.guard():
            if trace is None:return _run_main(config,deadline)
            return _run_main(config,deadline,trace=trace)
    except Exception as exc:
        if trace is not None:
            trace.failure(exc)
            trace('failure_receipt')
        from .common import write_json,strict_json
        output=no_links(Path(os.environ.get('BB_WORKSPACE','/workspace'))/'output')
        if output.is_dir():
            changed=[]
            report=output/'runtime-state/run-report.json'
            if report.is_file():
                try:changed=strict_json(report.read_text(encoding='utf-8'))['candidate']['modified_paths']
                except (ValueError,KeyError):pass
            write_json(output/'agent-result.json',{'schema_version':'0.1','status':'failed',
                'message':'hosted_execution_failed:'+type(exc).__name__,'modified_paths':changed})
        print('Hosted execution failed: '+type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
