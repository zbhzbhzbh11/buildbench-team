# my-agent next-development — 五项缺陷修复

这是基于 0.4.3 的独立开发副本，不是已发布的 0.4.4。旧版本、旧 ZIP 和十例实验保持冻结。内部继承的版本常量及 agent.yaml 暂未作为新正式发布版本变更；外层报告用 next-development、实现哈希及新状态版本区分。

## 本次改动

- 优先识别因果错误，忽略已明确忽略的 distclean 失败、0 failed 成功文本；基线匹配保留具体文件/测试对象，不靠共同包装错误放行。
- 包内 debian/rules、control、symbols 与平台 case.json/manifest.json 明确分类；工具提供当前整文件 file_sha256，不要求为局部替换读取整个文件。
- 关键日志优先保留、重复读取去重；上下文裁剪、分页和超限都显式记录。完整请求也受传输大小约束。
- 每个决策周期保存可核查的分析摘要、假设、预期变化、依赖、未知项与宿主构建结果；不是保存私有逐字推理。变化后的证据须重新校验。
- 没有补丁但有合法可恢复缺口时，允许下一周期先补证。相同任务最多补一次，无进展会停止；无补丁不重建相同源码。
- JSON/工具错误可分类，失败调用照样计入预算；已绑定的构建终态清 active，未知构建保留待查询指针。
- 新增 JSON 回复规范：三类动作模板、统一工具参数边界、字段级错误反馈与最多两次限额纠错；严格 Schema 仅在现有网关完整协议探测通过后显式启用。

## 循环与状态

决策周期 ≠ 候选构建次数。例如第一周期 diagnosis、第二周期 edit_plan，只构建一个修复候选。

新状态是 loop-state.2 / repair-state.2 / loop-result.2，分别记录 decision_cycle、candidate_round、latest_build_id。旧 repair-state.1 输入仍兼容；旧运行请用原冻结实现恢复，不能用新代码原地迁移。

默认最多 3 个决策周期，因此最多 3 个候选，另有一次基线构建。全局仍是 200 万保守单位、30 次模型尝试、120 次请求工具、4800 秒；每次构建最多 600 秒。正式配置按旧批次保留单周期 20 次调用、100 万单位、1200 秒；环境变量未加载时 Budget 的通用默认值不同，运行前应核对。

模型生成候选 → 静态/安全检查 → 宿主固定快照 → 实际干净构建 → 写入反馈和分析记忆 → 成功退出或进入下一周期。模型声称成功不算成功。

## 运行方式

在新 WSL 原生目录中复用已审核的旧镜像和 /home/wzy/.config/buildbench/novacode-env.sh 配置，不从头搭建。密钥只进入进程环境，不进入提交包或报告。

```bash
source /home/wzy/.config/buildbench/novacode-env.sh
bash tools/run-iterative-development-case.sh \
  --source /absolute/pristine-source \
  --log /absolute/target-failure.log \
  --case-json /absolute/case.json \
  --build-profile /absolute/reviewed-build-profile.json \
  --run-dir /absolute/new-run
```

恢复只使用相同实现、环境、配置和原截止时间：

```bash
bash tools/run-iterative-development-case.sh \
  --build-profile /absolute/reviewed-build-profile.json \
  --run-dir /absolute/existing-run --resume
```

旧十例固定回归用独立工具 文档/五项修复验收/run_fixed_batch.py。默认仅预检，需显式 --execute-paid 才调用模型；断点批次可用 --resume-batch，不重跑已完成 Case。不要将仅预检目录当作付费批次目录。

## 验收与边界

原有 115 项测试文件未修改，新增 25 项独立验收在 文档/五项修复验收/。复用了本机缓存的 Python 3.11.9 镜像，断网验收；正式版本仍需后续发布检查。

详细实现和结果见 docs/five-fixes-status.md 及工作区 文档/五项修复验收/执行记录.md。

正式 python -m src.main 仍是单轮候选生成入口，不导入宿主 Docker 工具、不声称真实构建成功。启发式保护不能证明功能和 ABI 正确；符号链接、任意 shell、增删源码文件、修改测试及补丁容器仍不支持。构建容器按任务留存供恢复审计，不自动删除。

本次离线验收通过不代表修复率已经提高。旧十例真实回归尚需独立批准；没有生成新正式 ZIP，也未运行 bb ready。
