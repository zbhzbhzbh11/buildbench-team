# 示例 Agent

本目录只保存教学和协议回归示例，不是正式参赛 Agent。

- `hello-agent/`：由 Build-Bench Agent Baseline `0.1.0-rc.3` 的 `./bb bootstrap my-agent` 生成，随后原样实现官方快速开始的 Hello 修复。
- 正式开发代码位于仓库根目录的 `agent/`。

Hello 示例知道公开 Case 的固定文件名和错误文本，只能用于验证 Starter Kit、ZIP 上传与 Hosted Smoke Test 链路。不要把其中的固定替换逻辑复制到正式 Agent。
