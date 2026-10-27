# Runner 初始化与回传排查计划

**目标：** 核验 cysignals 的既有 Runner 修复，并修复同类异常无法定位的问题。

**范围：** 独立分支中的 Runner 和离线测试。正式 Agent、既有实验、账本、候选和官网任务保持原状态。

**基线：** 已 fetch 的 origin/main 26b5725；快进至现有 Runner 修订 5ab3d3e，包含 65797533 的初始化哈希修复。

## 设计

沿用 65797533 区分原生证明与 Agent 的哈希格式，沿用 5ab3d3e 对符号链接原文进行比较。
新修改增加 Runner 异常诊断：保留原 model_status、stop_reason、build_status；只将精确匹配的已知 ValueError 错误码写入结果。
未知错误只记固定的 unclassified_execution_error。阶段区分 Agent 初始化与 Agent 执行。不复制任意异常文本、路径、凭据或堆栈。
排查又复现了两处合法 epoch 附件名误拒：controlled_runtime.verified_delivery 与 PracticalFinalBridge。
两处统一调用现有 source.source_filename，保留原有非法路径错误码、文件类型、大小、哈希和退出后交付身份检查。

## 实施与验证

- [x] 执行既有启动、归档、POSIX 回传和恢复测试，记录平台限制。
- [x] 添加本次初始化错误、其他已知输入错误、未知文本与错误类型的回归测试，先确认失败。
- [x] 在 controlled_runtime.py 的异常处理边界添加最小诊断映射。
- [x] 先复现合法 epoch 文件名误拒，再统一两条通用验收路径的文件名合同，验证非法路径仍被拒绝。
- [x] 执行新测试及相关既有测试；在 Linux 中验证原生路径和符号链接边界。
- [x] 记录已确认问题、已有修复和验证限制；更新仓库外开发进度后提交本地修订。

不恢复真实 Agent，不执行 Case 构建，不读取个人凭据，不调用模型，不修改主实验冻结身份。
