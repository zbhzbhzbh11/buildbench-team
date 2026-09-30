# Source in the WSL shell that already holds BB_DEV_MODEL_*.
# Codex-Plus gpt-5.6-luna high-context published CNY prices are used
# conservatively for every call, including shorter contexts and cache hits.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo 'Source this file in your configured WSL shell.' >&2
  exit 2
fi
if [[ -z "${BB_DEV_MODEL_BASE_URL:-}" || -z "${BB_DEV_MODEL_NAME:-}" || -z "${BB_DEV_MODEL_API_KEY:-}" ]]; then
  echo 'BB_DEV_MODEL_BASE_URL, BB_DEV_MODEL_NAME or BB_DEV_MODEL_API_KEY is missing in this shell.' >&2
  return 2
fi
if [[ "${BB_DEV_MODEL_BASE_URL%/}" != 'https://ai.novacode.top/v1' || "${BB_DEV_MODEL_NAME}" != 'gpt-5.6-luna' ]]; then
  echo 'This pricing preset is only for NovaCode Codex-Plus gpt-5.6-luna.' >&2
  return 2
fi
if [[ -n "${BB_FULLFILE_MAX_USD:-}${BB_FULLFILE_INPUT_USD_PER_M:-}${BB_FULLFILE_OUTPUT_USD_PER_M:-}${BB_FULLFILE_BATCH_MAX_USD:-}" ]]; then
  echo 'Unset old BB_FULLFILE_*_USD variables before selecting CNY accounting.' >&2
  return 2
fi
case "${1:-pilot}" in
  pilot)
    export BB_FULLFILE_BATCH_MAX_CNY=20
    export BB_FULLFILE_BATCH_MAX_CALLS=48
    ;;
  daily)
    export BB_FULLFILE_BATCH_MAX_CNY=50
    export BB_FULLFILE_BATCH_MAX_CALLS=240
    ;;
  full)
    export BB_FULLFILE_BATCH_MAX_CNY=200
    export BB_FULLFILE_BATCH_MAX_CALLS=1000
    ;;
  *)
    echo 'Usage: source tools/fullfile_codex_plus_budget.sh {pilot|daily|full}' >&2
    return 2
    ;;
esac
export BB_FULLFILE_MAX_CNY=10
export BB_FULLFILE_INPUT_CNY_PER_M=0.6
export BB_FULLFILE_OUTPUT_CNY_PER_M=2.7
export BB_FULLFILE_PRICING_BASIS='NovaCode Codex-Plus high-context published prices; conservative estimate'
export BB_FULLFILE_MAX_ROUNDS=12
export BB_FULLFILE_MAX_TOKENS=160000
export BB_FULLFILE_MAX_SECONDS=600
export BB_FULLFILE_PROTOCOL=responses
export BB_FULLFILE_JSON_MODE=1
export BB_FULLFILE_MODEL_TIMEOUT_S=180
echo "Full-file budget: ${1:-pilot}; CNY cap ${BB_FULLFILE_BATCH_MAX_CNY}; call cap ${BB_FULLFILE_BATCH_MAX_CALLS}."
