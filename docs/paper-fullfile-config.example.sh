# 在 Linux shell 中设置；密钥只从私有环境或密钥管理器注入。
export BB_FULLFILE_BASE_URL='https://provider.example/v1'
export BB_FULLFILE_MODEL='replace-with-approved-model'
export BB_FULLFILE_PROTOCOL='chat_completions' # Codex-Plus 的 Responses 路线改为 responses
export BB_FULLFILE_JSON_MODE='0'            # Responses JSON 对象格式可设 1
export BB_FULLFILE_MODEL_TIMEOUT_S='60'        # 1..180 秒
# export BB_FULLFILE_API_KEY=...  # 必须在运行环境中另外注入，不能提交到仓库。
export BB_FULLFILE_MAX_USD='2.00'          # 单 Case 硬上限，按下方单价预留
export BB_FULLFILE_BATCH_MAX_USD='20.00'   # 本次批量总上限；请按实际授权修改
export BB_FULLFILE_BATCH_MAX_CALLS='120'   # 本次批量总模型调用次数
export BB_FULLFILE_INPUT_USD_PER_M='1.00'  # 模型实际输入单价，美元/百万 token
export BB_FULLFILE_OUTPUT_USD_PER_M='4.00' # 模型实际输出单价，美元/百万 token
export BB_FULLFILE_MAX_ROUNDS='12'
export BB_FULLFILE_MAX_TOKENS='160000'
export BB_FULLFILE_MAX_SECONDS='600'
