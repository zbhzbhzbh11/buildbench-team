# EvidenT 0.1.8：RISC-V固定5例免费预检

记录时间：2026-10-20 19:04（北京时间）。

5例材料检查完成，0例满足完整测试条件，0次模型调用，新增费用0元。全部标记材料阻塞，不计为Agent修复失败。实际运行分母0，修复成功率未定义。

|顺序|Case ID|方向|版本|原始源包|历史日志|环境／结果|
|---|---|---|---|---|---|---|
|1|lp-noble-wlrctl-dce14ac1e8|x86_64 → RISC-V|0.2.2-1|3件精确匹配；已干净解包|两份完整日志已恢复|构建配方及依赖缺失；未启动Agent|
|2|lp-noble-uhub-6d84782cad|ARM64 → RISC-V|0.4.1-3.2build2|DSC及2附件未找到|两份完整日志已恢复|构建配方及依赖缺失；未启动Agent|
|3|lp-noble-davs2-8fcc395af2|RISC-V → ARM64|1.6-1build1|DSC及2附件未找到|两份完整日志已恢复|构建配方及依赖缺失；未启动Agent|
|4|lp-noble-blis-a1eb50121a|RISC-V → x86_64|0.9.0-1build1|DSC及2附件未找到|两份完整日志已恢复|构建配方及依赖缺失；未启动Agent|
|5|lp-resolute-ggml-4c144b6f6b|ARM64 → RISC-V|0.9.8-2|DSC及2附件未找到|两份完整日志已恢复|构建配方及依赖缺失；未启动Agent|

10份历史日志由同目录response.body恢复，大小和SHA与原清单一致，包版本和源／目标架构已核验；这不是本轮原树构建。wlrctl三个原包附件从本机原始source/input恢复，大小、DSC引用和SHA匹配。未替换Case或方向，也未注入历史修复答案。wlrctl解包成功，签名因缺公钥未验证，已保留原始警告。

原21.5MB格式整理备份.zip内同样缺源码和构建环境；元数据及SHA256SUMS与指定目录一致，不属于解压遗漏。映射中的旧工作区不存在。164份Windows工作区环境候选和234份WSL候选均无指定环境SHA匹配。WSL有19处权限限制，不宣称全盘绝对不存在。

Validator镜像593013328b8b…已在本机缓存，完整Image ID、linux/arm64与归档一致。它不能补足各Case的manifest、buildconfig和锁定依赖；不需要为同一镜像重复下载。

Agent冻结：ade50d0923319daf6c87a8d30636b3d4442ef501，0.1.8；ZIP SHA256：a92d7eeccb62d8826c2c900eb722645070978c3257b90f413f5de09c81702a8e。18个提交文件与当前Agent逐字节一致。源码、提示词、轮数、重试和修复策略未修改。

免费启动器审计发现：runner默认Ledger30与既有100总账不兼容，直接Controller路径绕过总Deadline，个人LongCat完整请求墙钟限制及本轮额外10元预留门禁未验收。尚未修改启动器或宣称计时有效；材料可用后必须先作最小适配及Linux离线回归。LongCat静态配置LongCat-2.0／Responses，费率配置2／0.04／8元每百万未缓存输入／缓存输入／输出，未重新在线确认，不得据此立即付费开测。

累计结算¥52.68064128；未知预留¥27.067658；可用¥20.25170072。本轮追加支出上限10元；账本记录数及合计与启动前一致，未重置、清零或新建默认账本。

完整逐文件缺口、期望SHA、已归档来源URL、环境身份、搜索覆盖、运行器审计和可续接条件见结果目录的missing-files.json、missing-source-attachments.json、readiness-runtime.json和handoff.json。只有材料补齐并复现原始失败后才启动模型。不得把原树或源包解包成功写成构建通过；功能、测试和产物检查均未执行。

结果目录：/mnt/d/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z
