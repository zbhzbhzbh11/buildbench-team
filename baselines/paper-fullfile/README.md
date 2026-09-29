# Build-bench Full-File（比赛适配版）

独立论文基线；不修改 `agent/` 或演示 Agent。参考 [Build-bench 论文](https://arxiv.org/abs/2511.00780)及其 [公开实现](https://github.com/zcyyc/Build-bench) 的工具循环设计，独立编写。公开实现目录未见明确源码许可证，因此未复制其源码与提示词。

入口 `python -m src.main` 遵守比赛 v0.1 工作区协议。模型逐轮选择列表、读取、完整文件写入或结束；控制器执行并记录 `output/events.jsonl`。最终修复是 `work/repo` 的文件状态。线上不调用 OBS。构建成功只能由之后的目标架构验证确定。

必需环境变量：`BB_FULLFILE_BASE_URL`（OpenAI 兼容 HTTPS `/v1` 地址）、`BB_FULLFILE_MODEL`、`BB_FULLFILE_API_KEY`、`BB_FULLFILE_MAX_USD`、`BB_FULLFILE_INPUT_USD_PER_M`、`BB_FULLFILE_OUTPUT_USD_PER_M`。费用单位为每百万 token 美元。可选 `BB_FULLFILE_MAX_ROUNDS`、`BB_FULLFILE_MAX_TOKENS`、`BB_FULLFILE_MAX_SECONDS`。密钥仅由运行环境注入，不能写进包中。

当前官方 rc.3 本地 Runner 只向 Agent 容器显式注入 `BB_WORKSPACE` 和 `PYTHONPATH`；shell 中设置的模型变量不会自动传入 `./bb test` 或 `./bb ready`。需等待官方支持的凭据注入与联网方式，不能把密钥写进 Agent ZIP。
