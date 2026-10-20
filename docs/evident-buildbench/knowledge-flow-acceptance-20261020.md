# 0.1.8 知识库修复流程验收

分支：`evident-knowledge-flow-20261020`。基于 0.1.7 的 `ddf17188081a8e2662c0e6c15cdfcaa3f6eb2596`，旧工作区及分支保留。三份架构 CSV、208 条历史 JSONL 和清单原始字节没有修改。

## 四项结果

| 要求 | 实现 | 验证证据 |
|---|---|---|
| 首次修改前查库 | 控制器按最新失败日志自动查询架构和历史库，结果进入首个模型请求；未交付前禁止写入。无匹配、禁用、不可用、预算关闭可继续源码诊断。 | 六方向打包回放全部通过；直接绕过、首次请求内容、反馈后新日志均有回归测试。 |
| 历史案例展开 | 返回截断字段，按固定库哈希和内容哈希分页读取完整策略视图，每页至多 4000 字符。 | 拼回完整 JSON，并读全原先被裁成 350 字符的 2285 字符证据；多个候选方法可展开；排除/隐藏/版本/偏移检查通过。 |
| 知识追溯到修改 | 每次修改要求采用 ID 与理由，回执快照绑定库版本、来源、文件前后哈希和实际 diff；无适用引用时允许明确声明源码/日志依据。 | 六方向均将两类引用绑定到真实文件修改；虚构 ID、新反馈后的旧 ID、同一响应中尚未送达的查询结果均不能作为采用依据。 |
| 预算不足收尾 | 余额低于控制器阈值时关闭可选检索；每次请求结算后复查。耗尽时保存当前候选与证据，开发模式尝试可用外部验证。 | 打包验证低余额继续修改/结束、修改后耗尽保留候选、初始零预算无需模型传输；单测验证开发回调仍收到最终候选。 |

采用关系标记为 `model_declared_adoption`，是可审计的模型声明，不能独立证明该知识造成了修复收益。预算预留额是沿用计价公式的保守估算；关闭检索不保证所有剩余金额都足够发送下一请求。

## 验证结果与边界

- `python -B -m unittest discover -s tests -v`：104 项，103 通过、1 项 Windows 链接权限跳过。
- `python -B scripts/validate_knowledge.py --output <全新目录>`：六个架构转换进程及三个预算进程全部通过。只替换外部模型传输，正式入口、检索、分页、编辑、账本与轨迹均使用产品代码。
- 宿主测试 41 项：25 通过、12 跳过、4 项环境错误；已在旧 0.1.7 分支复现同名错误：`test_git_identity_uses_existing_repo_after_caller_cwd_disappears`、`test_original_source_fallback_is_a_verified_bundle_input`、`test_quilt_existing_patch_applied_once_after_export`、`test_source_export_restores_linux_modes_after_shared_filesystem_changes`。原因涉及 Windows 不能删除当前工作目录、缺少 Debian `dpkg-source`/宿主工具。
- 独立代码复核发现的请求结算后预算阈值、无关元数据影响同包排除两个边界均已修复，新增测试覆盖。
- 没有真实模型 API 调用、真实软件包原生构建或修复率对照；不据此声明修复率提升或真实软件包修复成功。

## 本地原始证据

所有输出位于工作区的 `文档/知识库流程完善-20261020/`：

- `agent-tests-final.txt`：完整 Agent 测试结果。
- `packaged-final/verification.json`：六方向及预算场景汇总、包哈希、库哈希。
- `packaged-final/<方向>/output/trajectory.json`：先查询、展开、再修改的完整调用顺序和修改回执。
- `packaged-final/<方向>/output/model-observed-history-pages.json`：实际送入模型请求的历史展开页面。
- `packaged-final/budget-*/output/case-result.json`：预算关闭与收尾结果；`model-requests.json` 为确定性模型实际收到的请求。
- `host-tests.txt` 与 `host-tests-old-0.1.7.txt`：新旧版本的宿主环境错误对照。

预算测试账本包含人为注入的先前支出/未知预留记录；其中 `http_calls` 沿用账本记录数，包含这些合成记录，不能视为真实网络调用次数。初始零预算场景的实际模型请求列表为空。
