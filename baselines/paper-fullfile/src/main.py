"""Competition v0.1 entrypoint. The platform owns work/repo and validates it later."""
import json
import math
import os
from pathlib import Path

from .core import run
from .provider import Provider
from .capabilities import BASES, PROVIDERS
from .provider import strict_json


def model_settings(env):
    """Bind credentials to one named provider. Never reuse a generic API_KEY."""
    provider = provider_name(env)
    prefix = provider.upper()
    legacy = provider == 'openai'
    base = env.get('BB_FULLFILE_BASE_URL') or env.get(prefix + '_BASE_URL') or (
        env.get('BB_DEV_MODEL_BASE_URL') if legacy else None) or BASES[provider]
    model = env.get('BB_FULLFILE_MODEL') or env.get(prefix + '_MODEL') or (
        env.get('BB_DEV_MODEL_NAME') if legacy else None)
    key = env.get('BB_FULLFILE_API_KEY') or env.get(prefix + '_API_KEY') or (
        env.get('BB_DEV_MODEL_API_KEY') if legacy else None)
    if not all(isinstance(value, str) and value.strip() for value in (base, model, key)):
        raise ValueError('missing_provider_configuration')
    return base, model, key


def provider_name(env):
    value = env.get('BB_FULLFILE_PROVIDER')
    value = 'longcat' if value == 'meituan' else value
    if value not in PROVIDERS:
        raise ValueError('choose_explicit_fullfile_provider')
    return value


def action_mode(env):
    mode = env.get('BB_FULLFILE_MODE')
    if mode is None and 'BB_FULLFILE_NATIVE_TOOLS' in env:
        flag = env['BB_FULLFILE_NATIVE_TOOLS']
        if flag not in ('0', '1'):
            raise ValueError('invalid_native_mode_flag')
        mode = 'native' if flag == '1' else 'json'
    if mode is None and env.get('BB_FULLFILE_JSON_MODE') == '1':
        mode = 'json'
    if mode not in ('native', 'json'):
        raise ValueError('choose_explicit_fullfile_mode')
    return mode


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
                            protocol=os.environ['BB_FULLFILE_PROTOCOL'],
                            mode=action_mode(os.environ), provider_id=provider_name(os.environ),
                            parameters=strict_json(os.environ.get('BB_FULLFILE_PARAMETERS_JSON', '{}')),
                            diagnostic_dir=output,
                            native_call_policy=os.environ.get('BB_FULLFILE_NATIVE_CALL_POLICY'))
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
    except (ValueError, OSError, KeyError, TypeError) as exc:
        # Report stable codes only; config and OS exception messages can contain credentials.
        code = str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum() else type(exc).__name__
        (output / 'agent-result.json').write_text(json.dumps({'schema_version': '0.2', 'status': 'completed',
            'method_id': 'paper-fullfile-reliability.2', 'baseline_status': 'environment_error',
            'error_details': {'stage': 'configuration', 'code': code, 'recoverable': False},
            'message': code}), encoding='utf-8')
        print('environment_error: ' + code)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
