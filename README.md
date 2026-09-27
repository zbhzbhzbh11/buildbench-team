# my-agent 0.4.3 — 证据保留的开发修复闭环

0.4.2 原目录保持不变。当前版本在单轮 agent 外增加宿主开发控制器，默认最多 3 轮：修复 → 干净构建 → 记录反馈 → 下一轮。只在真实匹配的构建及制品检查通过后报告 `verified_success`。

## 组成

- `agent/`：正式可打包的 Python Agent，保留协议及单轮行为。
- `tools/iteration_controller.py`：开发外层循环、持久化预算、源码快照、恢复与结果报告。
- `tools/build_backend.py`：宿主侧 Docker Debian 构建适配器，不进入 Agent ZIP。
- `tools/tests/`：模拟后端测试；模拟成功为 `synthetic_success`，不计作真实修复。
- `docs/implementation-status.md`：实现范围、验收结果和剩余前置条件。

## 开发闭环运行

在 Linux/WSL 中执行，工作目录使用 WSL 原生文件系统；Python 3.11 为声明的运行版本。需要独立 Docker 引擎、目标架构的预置依赖镜像，以及授权的 `BB_DEV_*` 模型配置。镜像必须使用真实 SHA-256 固定，示例中的全零哈希不可运行。

当前后端只接收已解压且含 `debian/control`、`debian/rules`、`debian/changelog` 的普通文件源码树。不直接接收 `.dsc`/tarball，不自动构建依赖镜像；依赖、发行版与目标 ISA 必须事先审核。不会自动拉镜像，也不会调用官方 Validator。

```bash
bash tools/run-iterative-development-case.sh \
  --source /absolute/pristine-source \
  --log /absolute/target-failure.log \
  --case-json /absolute/case.json \
  --build-profile /absolute/reviewed-build-profile.json \
  --run-dir /absolute/new-development-run
```

模型配置沿用 `BB_DEV_ALLOW_NETWORK=1`、`BB_DEV_MODEL_BASE_URL`、`BB_DEV_MODEL_NAME`、`BB_DEV_MODEL_API_KEY`；密钥仅由环境传入，不能进入源码、状态或提交包。不替用户选择付费模型；已有配置仅在用户授权后加载。

### 复用本机已经搭建的环境

本机旧配置位于 WSL 的 `/home/wzy/.config/buildbench/novacode-env.sh`，旧镜像和公开 Case 重建记录都可复用；不需要从头安装。经用户授权后，在原生 WSL 工作目录中加载该脚本，密钥仍只进入进程环境。

新增 `tools/prepare_existing_case.py` 校验公开原始源码归档，再用本地缓存解包镜像重新解包，并从旧报告锁定构建镜像 SHA-256；不读取历史修复源码、不拉镜像、不安装依赖。

旧单轮配置的保守预算可能高于新版默认全局预算。本次验收显式使用 `BB_DEV_LOOP_MODEL_TOKEN_BUDGET=1000000`，该额度由所有外层轮次共享，仍受 30 次请求、3 轮和时间上限约束，不是实际计费 Token。

本机复用命令及真实验收过程见 [旧环境复用验收记录](docs/existing-environment-validation.md)。

```bash
bash tools/run-iterative-development-case.sh \
  --build-profile /absolute/reviewed-build-profile.json \
  --run-dir /absolute/existing-development-run --resume
```

恢复支持已持久化构建意图的中断/待定运行，以及已提交反馈的轮次边界；不自动重跑中断的模型修复，不重复提交不确定任务。源码、实现、配置、环境及原始截止时间必须匹配。完成的终态运行不能直接恢复。

## 四类信息

- 最新构建反馈：状态、错误、日志、源码/环境/任务绑定。
- 历史修改：具体旧文本 → 新文本、文件及哈希、验证结果；大文本以明确标记的片段进入模型，完整记录保留磁盘。
- 已有分析：仅复用依赖哈希仍匹配的结果；修改后的源码证据重新收集。
- 领域知识：两条来自 GCC、Debian 官方文档的通用提示，按错误检索；不匹配时为空。

候选去重针对“相同完整源码 + 相同环境 + 已确认失败”，不把每个局部修改都判作无效。超时和基础设施故障不生成硬负面证据。缺少完整新日志时安全停止，避免使用旧报错继续猜修。

## 测试

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=agent:. python3 -m unittest discover -s agent/src/tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=agent:. python3 -m unittest discover -s tools/tests -v
```

## 重要边界

正式 `python -m src.main` 不导入宿主工具、不执行构建，只生成未验证候选；开发闭环不代表官方运行环境提供相同验证能力。首版不编辑归档、测试、元数据或补丁容器，不增删任意源码文件。

后端固定运行 `dpkg-buildpackage -us -uc -b`，网络关闭、权限受限、构建副本隔离，并检查必需包名和制品架构。预置镜像及包脚本仍需人工审核；启发式静态检测不能证明语义正确，也不能保证所有测试都运行。

构建容器以任务 ID 留存供恢复/审计，不自动删除。使用后按运行记录清理具体容器及任务目录，不能大范围删除环境或旧运行。
