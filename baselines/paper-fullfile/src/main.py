"""Competition v0.1 entrypoint. The platform owns work/repo and validates it later."""
import json
import math
import os
import subprocess
from pathlib import Path

from .core import run
from .provider import Provider


def model_settings(env):
    """Prefer baseline overrides, then reuse the team's existing dev provider settings."""
    base = env.get('BB_FULLFILE_BASE_URL') or env.get('BB_DEV_MODEL_BASE_URL')
    model = env.get('BB_FULLFILE_MODEL') or env.get('BB_DEV_MODEL_NAME')
    key = env.get('BB_FULLFILE_API_KEY') or env.get('BB_DEV_MODEL_API_KEY')
    if not all((base, model, key)):
        raise ValueError('missing_provider_configuration')
    return base, model, key


def budget_settings(env):
    groups = {unit: (f'BB_FULLFILE_MAX_{unit}', f'BB_FULLFILE_INPUT_{unit}_PER_M',
                     f'BB_FULLFILE_OUTPUT_{unit}_PER_M') for unit in ('USD', 'CNY')}
    present = [unit for unit, names in groups.items() if any(env.get(name) for name in names)]
    if len(present) != 1:
        raise ValueError('choose_one_cost_currency')
    unit = present[0]
    names = groups[unit]
    if not all(env.get(name) for name in names):
        raise ValueError('missing_cost_configuration')
    cap, input_price, output_price = (float(env[name]) for name in names)
    if not all(math.isfinite(x) for x in (cap, input_price, output_price)) or cap <= 0 or min(input_price, output_price) <= 0:
        raise ValueError('invalid_cost_configuration')
    return unit, cap, input_price, output_price


def main():
    root = Path(os.environ.get('BB_WORKSPACE', '/workspace'))
    output = root / 'output'
    output.mkdir(exist_ok=True)
    try:
        base_url, model_name, api_key = model_settings(os.environ)
        currency, max_cost, input_price, output_price = budget_settings(os.environ)
        provider = Provider(base_url, api_key, model_name,
                            timeout=int(os.environ.get('BB_FULLFILE_MODEL_TIMEOUT_S', '60')),
                            protocol=os.environ.get('BB_FULLFILE_PROTOCOL', 'chat_completions'),
                            json_mode=os.environ.get('BB_FULLFILE_JSON_MODE', '0') == '1',
                            diagnostic_dir=output)
        template = (Path(__file__).parent / 'full_file_prompt.txt').read_text(encoding='utf-8')
        commit = os.environ.get('BB_FULLFILE_CODE_COMMIT', 'unknown')
        result = run(root, provider, provider.model, template, max_rounds=int(os.environ.get('BB_FULLFILE_MAX_ROUNDS', '12')),
                     max_tokens=int(os.environ.get('BB_FULLFILE_MAX_TOKENS', '80000')),
                     max_seconds=int(os.environ.get('BB_FULLFILE_MAX_SECONDS', '600')),
                     max_cost=max_cost, input_price_per_m=input_price, output_price_per_m=output_price,
                     currency=currency,
                     code_commit=commit, dataset_sha256=os.environ.get('BB_FULLFILE_DATASET_SHA256', 'unknown'),
                     provider_base_url=base_url,
                     pricing_basis=os.environ.get('BB_FULLFILE_PRICING_BASIS', 'configured_per_million_token_prices'))
        print(json.dumps({'baseline_status': result['baseline_status'], 'changed_paths': result['changed_paths']}))
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        (output / 'agent-result.json').write_text(json.dumps({'schema_version': '0.1', 'status': 'completed',
            'baseline_status': 'environment_error', 'message': str(exc)[:200]}), encoding='utf-8')
        print('environment_error: ' + str(exc)[:200])
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
