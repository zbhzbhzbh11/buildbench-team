# M1 独立适配离线验收

已实现 Python3.11 标准库 Agent，基于原始 EvidenT 唯一决策循环。保留四类证据、全文修改、候选绑定反馈和跨轮历史。历史答案库关闭，知识允许空命中。首版不移植有评测重叠风险的知识数据，不新增局部编辑。

Agent 测试32项：文件越界/链接/输入保护、长文件与重复读取、hash版本、真实写入回执、失败回滚、缓存失效、最新反馈、Debian元数据、真实多工具配对、非法JSON、截断不写入、未知用量、超时、累计HTTP超过110不终止、原子并发预留、停滞合法finish。Windows31通过、1项链接权限测试跳过；Linux32通过。

宿主5项通过，包括真实dpkg-source双次quilt导出、完整树往返、可执行位和干净diff重放；正式冻结缺失/包变更拒绝、已完成Agent仅恢复导出、未完成Agent不自动重跑。

一次独立只读审查发现2项Important已修复：正式evaluate强制冻结和包/commit/清单/参数身份；完成后导出中断恢复，不重复模型调用。宿主JSON改为原子替换。原始RED与后续GREEN由会话工具记录；运行原始证据在本轮测试目录。

实际官方 rc.3 ./bb check、./bb package 已通过。当前标准包SHA256为6c9b55545816d2c1d28a4e7a1fddd7be236410c69bdaaa8338d65ded1ed111cc，15文件，14422字节。官方目录不允许tests，README实际必需，因此构造只含agent.yaml/requirements.lock/src/README.md的独立提交树；未修改旧正式入口。官方容器只挂载Starter Kit根可写，故ZIP生成到其独立dist文件后复制核SHA。

包不含旧EvidenT外部引用、MCP/SDK安装要求、宿主工具、数据集、密钥或账本。未运行bb ready；不称比赛就绪。真实模型/Case及网页成绩仍待M2—M4。

当前官方团队已登录“西电构智”，历史6次验证均终态，无活动任务。数据集显示v0.1-target-evidence-20260912T1308Z，与历史验证一致。网页当前接收manifest.json和各Case的worktree/input完整Debian源包。
