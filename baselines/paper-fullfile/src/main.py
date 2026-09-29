"""Competition v0.1 entrypoint. The platform owns work/repo and validates it later."""
import json
import os
import subprocess
from pathlib import Path

from .core import run
from .provider import Provider


def main():
    root = Path(os.environ.get('BB_WORKSPACE', '/workspace'))
    output = root / 'output'
    output.mkdir(exist_ok=True)
    try:
        required = ('BB_FULLFILE_BASE_URL', 'BB_FULLFILE_MODEL', 'BB_FULLFILE_API_KEY',
                    'BB_FULLFILE_MAX_USD', 'BB_FULLFILE_INPUT_USD_PER_M', 'BB_FULLFILE_OUTPUT_USD_PER_M')
        if any(not os.environ.get(key) for key in required):
            raise ValueError('missing_provider_or_cost_configuration')
        max_usd = float(os.environ['BB_FULLFILE_MAX_USD'])
        input_price = float(os.environ['BB_FULLFILE_INPUT_USD_PER_M'])
        output_price = float(os.environ['BB_FULLFILE_OUTPUT_USD_PER_M'])
        if max_usd <= 0 or min(input_price, output_price) <= 0:
            raise ValueError('invalid_cost_configuration')
        provider = Provider(os.environ['BB_FULLFILE_BASE_URL'], os.environ['BB_FULLFILE_API_KEY'],
                            os.environ['BB_FULLFILE_MODEL'])
        template = (Path(__file__).parent / 'full_file_prompt.txt').read_text(encoding='utf-8')
        commit = os.environ.get('BB_FULLFILE_CODE_COMMIT', 'unknown')
        result = run(root, provider, provider.model, template, max_rounds=int(os.environ.get('BB_FULLFILE_MAX_ROUNDS', '12')),
                     max_tokens=int(os.environ.get('BB_FULLFILE_MAX_TOKENS', '80000')),
                     max_seconds=int(os.environ.get('BB_FULLFILE_MAX_SECONDS', '600')),
                     max_usd=max_usd, input_usd_per_m=input_price, output_usd_per_m=output_price,
                     code_commit=commit, dataset_sha256=os.environ.get('BB_FULLFILE_DATASET_SHA256', 'unknown'))
        print(json.dumps({'baseline_status': result['baseline_status'], 'changed_paths': result['changed_paths']}))
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        (output / 'agent-result.json').write_text(json.dumps({'schema_version': '0.1', 'status': 'completed',
            'baseline_status': 'environment_error', 'message': str(exc)[:200]}), encoding='utf-8')
        print('environment_error: ' + str(exc)[:200])
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
