# 切换 NovaCode 与 LongCat

基准代码分支：`evident-rpm-effective14-20261008`。
接入分支：`evident-model-longcat-20261011`。这次只增加请求参数选择、密钥保存与配置切换；不修改 RPM 修复规则、构建器或候选判定。

## 1. 隐藏输入保存 LongCat 密钥

在自己的 Windows PowerShell 中运行（提示后粘贴密钥并回车）：

```powershell
cd 'D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\EvidenT-rpm-local-worktree'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Save-LongCatKey.ps1
```

密钥输入不回显，不会作为命令文本进入历史。保存为仓库外 `EvidenT-resources/model-secrets/longcat.credential.xml`，使用 Windows DPAPI 加密，只能由同一 Windows 账户在同一台电脑解密。密钥更新时使用 `-Replace`。

## 2. 切换模型

在要启动测试的同一个 PowerShell 窗口运行：

```powershell
& .\scripts\Use-ModelProfile.ps1 -Profile longcat
```

LongCat 使用模型 `LongCat-2.0`、SDK Base URL `https://api.longcat.chat/openai/v1`、字段 `max_tokens`。

切回现有 NovaCode 配置：

```powershell
& .\scripts\Use-ModelProfile.ps1 -Profile novacode
```

脚本从原 `.env` 读取共同修复设置，不改写 `.env`。修复模型及可选日志分析模型指向同一服务。当前共同设置为 30 次模型调用、最后 8 次优先收尾、120 次工具调用、每次最大输出 16000、超时 180 秒；目标 Python 和 Docker 配置不变。独立启动的另一个 PowerShell 窗口需要重新加载模型配置。

## 3. 验证 API 与工具调用

```powershell
& .\scripts\Use-ModelProfile.ps1 -Profile longcat -Probe
```

验证最多三个请求：普通对话、函数工具调用、工具结果回传。仅使用合成字符串，不发送 RPM 源码或构建日志；发生错误立即结束，不自动重试。报告写入 `runs/model-probes/<时间>/result.json`，记录实际请求次数、返回的 token 用量和状态，不保存密钥或服务错误原文。

只有报告 `status=passed` 且 `tool_roundtrip_passed=true`，才表明基本 agent 协议验证通过；这不是 RPM 修复成功的证据。

## 4. 后续对照测试

接口通过后使用原固定 31 例清单：`../RISC-V-rpm-31-test-selection.json`。两个模型使用相同核心代码、Docker 镜像与预算，新建各自的输出目录。配置加载后仍按现有方式设置固定 strict 配置并运行评测：

```powershell
$env:EVIDENT_LOCAL_CONFIG_PATH = (Resolve-Path .\runs\local\runtime-recovery-20260929\strict-config.json).Path
$env:EVIDENT_LOCAL_PROFILE = 'strict-docker'
$env:EVIDENT_VALIDATOR_BACKEND = 'docker'
$testOutput = 'runs/local/longcat31-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& .\.venv\Scripts\python.exe -X utf8 -B scripts/run_ten_case_evaluation.py `
  --manifest ..\RISC-V-rpm-31-test-selection.json `
  --output-dir $testOutput
```

这条命令会执行完整构建与模型修复，不能当作连通性检查。本次接入阶段不自动启动 31 例测试。有效修复仍需原失败复现、候选构建及功能证据；两个服务的在线依赖环境、输出随机性与服务端默认思考行为可能影响比较，历史 14 例不保证重跑复现。

官方接口说明：https://longcat.ai/platform/docs/zh/api/chat
PowerShell 密钥加密说明：https://learn.microsoft.com/powershell/module/microsoft.powershell.utility/export-clixml
