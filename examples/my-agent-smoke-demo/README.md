# my-agent-smoke-demo 0.1.0：无模型协议演示副本

此副本仅用于检查上传包格式、入口、工作区读写、结果协议，以及公开 hello 案例的冒烟测试流程。它不是正式参赛的 LLM Repair Agent，不用于 Full Evaluation，不代表通用修复能力。

## 来源与行为

src/main.py、src/__init__.py 和 requirements.lock 直接复制自官方 Starter Kit 0.1.0-rc.2 的 agents/example-agent。保留官方示例的确定性演示逻辑；原示例与原 my-agent 均不修改。

入口 python -m src.main 读取 BB_WORKSPACE（默认为 /workspace），确认初始日志包含官方演示错误，检查 input/buildbench-hello.spec 中唯一的官方演示标记，再替换明确预设的失败块。源码修改写入 work/repo/input/buildbench-hello.spec，完成结果写入 output/agent-result.json。

仅使用 Python 标准库；不调用模型、网络、Docker 或 Validator，不需要地址、模型名称、密钥或 .env 文件。遇到不匹配的案例会失败，不宣称已经修复。

## 验证

从官方 Starter Kit 目录运行：

```bash
./bb ready --agent /absolute/path/to/agents/my-agent-smoke-demo --json
```

只有实际 ready 返回 succeeded 才表明该版本通过本地示例流程。上传后的托管检查以平台结果为准。不要把 hello 演示通过理解成符合正式参赛 LLM 和通用修复要求。
