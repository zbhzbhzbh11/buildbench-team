# 固定集合的官网源码覆盖归档

`website_coverage.py` 是离线归档和组包接口。它读取本轮冻结配置、请求、回执及源码身份，不加载执行后端，也不写回Case状态。原有修改候选组包入口继续使用原来的交付条件。正在运行的冻结Runner使用原代码。

| kind | 事实与材料 | 进入ZIP的条件 |
|---|---|---|
| modified_candidate | 本轮正常完成、请求已结算的合法净修改候选 | 候选、原始输入、DSC及附件身份完整，合同允许此类源码 |
| no_change_source_validation | 本轮正常无修改，终态源码树与启动基线相等，使用绑定的本轮原始DSC及附件 | 完整终态证据及平台对整包原样验证的明确支持 |
| abnormal_original_control | 模型异常、交付异常、输入阻塞或已隔离未知等事实，材料取绑定原始输入 | 保留原异常事实及平台对原包对照的明确支持 |

原样验证和原包对照的 `net_modified`、`agent_delivery` 均为false。这里的 `agent_delivery` 专指可进入原修改候选合同的交付。正常无修改执行仍在 `execution_fact` 中保留，异常及缺回执也保留原事实。所有新记录的 `repair_success=false`，真实官网结果另行绑定。这一接口不计算分数。

正常无修改需要本轮R1的成功退出、已结算请求、Agent结果、run_report、基线、准备证明及退出后的完整源码树快照。缺证据时生成 `pending_evidence` 记录，不生成可组包的材料。R2/R3不能通过此接口退回原始源码。

原始DSC和附件以字节身份归档，不重建源包，不解开内层源码树。源包名、版本和源码格式保持一致。外层成员仅接受受控的普通文件，拒绝越界路径、链接及重复成员。DSC未声明的安全额外输入留在私有归档并注明来源，公共ZIP只包含DSC和它声明的附件。Windows遇到合法POSIX冒号文件名时明确拒绝落盘，使用Linux处理。

接口如下，文件引用均含绝对路径、字节数和SHA256。

```python
archive_entry(kind, binding, target, allowed_roots=roots)
contract_decision(entry_ref, contract_ref, allowed_roots=roots, production=True)
make_coverage_bundle(entries, target, suite_id=suite, contract_ref=contract_ref,
                     allowed_roots=roots, production=True)
```

归档目录和组包目录通过同级临时目录完成后一次发布。重复调用须匹配同一身份，不覆盖原文件。包内 `manifest.json` 只使用官网公开格式。类别、执行事实及原样或对照标签保存在ZIP之外的 `sidecar.json`，不能向未公开的逐例字段随意添加标签。

合同记录采用 `buildbench-website-coverage-contract-v1`，包含版本、suite、官方证据引用及各kind明确的允许状态。测试合同只用于隔离夹具。真实材料组包要求官方合同来源，未知状态保留 `pending_contract`。合同允许离线形成某类源码包不等于当前suite、大小限制、槽位和任务阶段已获准上传。

200例覆盖清单始终保留全部Case ID，分别保存执行观察时间和材料核验时间。报告分开列修改包、无修改原样材料、异常原包对照材料及未完成原因。组包完成不启动上传，全部其他R1处理完毕及挂起回执核验后，仍须按既定平台准入规则集中分批提交。官网对原样或原包对照的构建通过需要单列，不记为净修改修复通过。

免费测试入口如下。

```powershell
python -X utf8 -B -m unittest -v tools.evident_eval.tests.test_website_coverage
```
