"""Competition v0.1 entrypoint. Model configuration never enables build access."""
from __future__ import annotations
import os
from pathlib import Path
from .case_loader import Workspace
from .common import AgentError
from .budget import Ledger, CaseBudget
from .controller import run
from .providers import Provider
from .runtime_config import RuntimeConfig
from .tool_registry import specs
from .policy_guard import no_links


def main() -> int:
    try:
        workspace = Workspace.load(Path(os.environ.get('BB_WORKSPACE','/workspace')),development=False)
        no_links(workspace.root / 'output')
        output = no_links(workspace.root / 'output/runtime-state')
        output.mkdir(parents=True,exist_ok=True)
        configuration_error = None
        try:
            config = RuntimeConfig.from_env()
        except AgentError as exc:
            configuration_error = str(exc)
            config = None
        http_limits = dict(max_attempts=None,provider_limits=None,stage_limits=None) if config and config.max_attempts is None else {}
        ledger = Ledger(output / 'budget-ledger.json',max_cny=config.max_cny if config else 10,**http_limits)
        case_budget = CaseBudget(seconds=config.max_seconds if config else 600,
                                 token_limit=config.token_limit if config else 80000,
                                 max_calls=config.max_attempts if config else 12,
                                 state_path=output / 'case-budget.json')
        provider = Provider(config.base_url,config.api_key,config.model,provider_id=config.provider,
                   protocol=config.protocol,mode=config.mode,parameters=config.parameters,timeout=60,
                   tool_specs=specs()) if config else None
        options = dict(max_output=config.max_output,max_attempts=config.max_attempts,
                       input_price=config.input_price,output_price=config.output_price,
                       pricing_basis=config.pricing_basis,rag_enabled=config.rag_enabled,
                       checkpoint_rounds=config.checkpoint_rounds,convergence_fraction=config.convergence_fraction) if config else {}
        report = run(workspace,provider,ledger,case_budget,output,**options,
                     code_commit=os.environ.get('BB_AGENT_CODE_COMMIT','unknown'))
        if configuration_error:
            report['termination']['code'] = configuration_error
            from .common import write_json
            write_json(output / 'run-report.json',report)
        print(report['termination']['kind']+'; target validation not run')
        return 0
    except AgentError as exc:
        print(str(exc))
        return 1
    except Exception:
        print('Agent input or execution error; no repair claimed')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
