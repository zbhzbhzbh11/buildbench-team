# 宿主时钟样本保存与固定三例验证计划

> **For agentic workers:** 使用系统排查与测试先行，按下列步骤连续执行；本轮已有用户明确执行授权。

**Goal:** 保存可复算的宿主原始时钟样本，通过实际写入到读取回归及100ms门禁后，再冻结、冒烟和验证固定三例。

**Architecture:** 新建仓库外宿主世代，旧冻结目录和封存证据不改。将计数字段与原始数组分开；实际写入器、JSON与严格读取器共同受测。正式Agent仍为0.4.10，不修改其行为或工具。

**Tech Stack:** Python3.11、PowerShell、WSL、现有Docker目标验证器和原生DeepSeek账本。

**Spec:** 本轮用户请求与上一轮停止报告 `docs/agent-candidate-edit-threecase-20261010T161404Z.md`。

## 全局约束

- 继续feature/fullfile-evident-success-first；开始时HEAD为0acd960，工作树干净。
- 新世代为tmp/clock-samples-threecase-20261010T171734Z；NATIVE为/home/han/clock-samples-threecase-20261010T171734Z。
- 准备6HTTP/3元；固定三例36HTTP/3元，每例12HTTP/1元/80000Token/600秒，余额不转移。
- 完整目标构建6次，原树3、候选最多3；串行、每例一次，不换例或重试结束的阶段。
- 阈值100ms；完整首区间，50ms宿主采样，无settling或选择性排除。
- 旧累计72HTTP/9完整构建/保守1.361568元保持，所有旧失败、原生ID、预留及准确来源映射保留。
- 不修改Case、原测试、知识库、可信归档或共享时钟服务；不自动push、PR、合并main或官方上传。

## 审查重点

- 实际WSL及Docker写入后仍有原始samples数组，计数单独保存。
- 首区间200ms、空样本和非有限数值必须拒绝，不能用passed=true绕过。
- 预冻结Windows与WSL时钟原始样本和运行退出码必须复算并绑定helper字节。
- 上一轮464项封存及HERE/NATIVE、继承3091旧文件和旧准确目录映射均不能改变。
- 当前阶段运行中的半文件不参加既有完成阶段扫描；已完成失败持续禁止后续付费动作。

## 执行任务

- [x] 新宿主保留旧56项纯回归，新增真实ClockObservation/DockerClockObservation写入→JSON→ready_clock的正例与首区间负例，保存真实RED。
- [x] 最小修复samples/sample_count。最终Windows Python3.11.7与WSL Python3.12.3各运行85项，整体OK，分别跳过1/0；独立代码复核无剩余重要阻断。旧77项结果与所有RED/导入失败保留。
- [x] 新history_binding.py从上一轮真实封存继承完整旧files与directories。独立核对3967文件、6目录映射和累计72HTTP/9构建/保守1.361568元。
- [x] 执行一次预冻结完整只读时钟观察。WSL内层166.272312ms、全程166.270937ms超过100ms；Windows2.745556ms通过，但WSL实际退出1。三份samples数组完整保留，停止付费阶段。
- [x] 正式55文件保持一致；宿主修复差异、计划与停止报告用于现有分支本次提交，仓库外开发进度已更新。实际check/package、冻结和冻结后时钟门禁因预冻结失败未执行。
- [ ] 同B DeepSeek冒烟及固定三例均未启动；不能把离线通过当作模型修复成功。
- [x] 预冻结失败纯审计/封存实际退出0，70索引条目/72文件，索引846cbfe9；独立最终交付审计通过，旧3967文件/6地图/6原生ID和正式55文件完整保持。脱敏报告与开发进度已更新，提交后另做核对。无freeze，未调用生产summary/export。
