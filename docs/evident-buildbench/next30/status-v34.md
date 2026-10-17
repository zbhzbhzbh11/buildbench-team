# v34：0.2.11＋DeepSeek三例API对照

完成3/3个独立episode；已完成episode中包构建通过1/3、有效修复1/3，未运行0例。结果只属于本次DeepSeek诊断，不能与LongCat成绩拼接。未运行及API故障单列，无官网或Smoke。

## 固定范围与接口

Agent/宿主源码仍为`28b98eea9399beab70b632bce1416e50a652c93a`，ZIP `ac1a4033d1a71731aba3cd1101f71d666dcf582c9e8659bbbd100e48e16d9c6a`；提示词、工具协议、v29三例环境、30轮/尝试、3次构建反馈、7轮停滞和请求重试均未改变。新目录为`/mnt/d/竞赛/build-bench/测试结果/evident-deepseek011-v29-target3-20261017T142104Z`。
显式development，个人`deepseek-flash`，`https://api.deepseek.com/responses`，reasoning none。官网当前将此ID映射为V4.1-Flash-1017；实际响应model字段保留于原始证据。当前空闲费率输入1、缓存0.02、输出4元/百万token，来自[官方费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。原账不重置，旧未知预留不释放。
Agent及Provider代码未改。旁路观察器仅记录endpoint、状态码、请求SHA/大小及打开连接耗时，不读正文、不记凭据、不添加请求或重试；4项离线测试通过，脚本SHA已冻结。该层与旧LongCat记录方式不同，作为诊断差异明示。

## 逐例结果

|Case|HTTP|模型停止原因|修改|包构建|有效修复|费用/元|
|---|---|---|---|---|---|---|
|libunwind|31次，均200|30轮上限|无|失败|否|0.26119324|
|cysignals|13次，均200|构建及产物验证通过|Python包装脚本|通过|是|0.03661484|
|libbpp-raa|43次，均200|3次构建反馈后结束|CMake及symbols|失败|否|0.33730608|

包构建、自身测试、功能/ABI质量分别保存在逐例JSON及完整日志。历史0.1.3的symbols修改成功只作构建来源，不是新版本删除要求的许可。未修改的原树不能算有效修复。

raa本episode共43次成功响应、3次模型构建反馈：首次修改CMake及symbols仍失败；第二次还原原树再构建仍失败；第三次再次修改仍失败。三次首错均为dpkg-gensymbols必需符号缺失。最终symbols还删除/弱化了要求，独立ABI证据不足，不计有效修复。delivery-004只核对并复用第三次同候选/环境的源包和回执（duplicate_validation=true），没有第四次后端构建或第四个修复episode。
cysignals仅修改Python包装脚本；bare/pari各运行同一组4个doctest文件和示例Cython扩展构建，6个产物身份与目标架构检查通过。此测试范围不冒充全部下游功能/ABI测试。

## API问题判断

本轮HTTP状态计数：{'200': 87}，传输错误0次。
libunwind的31次DeepSeek请求全部200，最大322874字节，26轮获得新证据、最大连续无进展1；未修改源码，最终因30轮上限forced_finish_round_limit结束。空的progress forced_finish事件列表不能代表没有强制结束：finish所在轮退出早于progress写入，以结果stop_reason为准。
LongCat同版libunwind此前26轮成功、5次HTTPError、未编辑。其失败请求205466字节且状态码未知。本次DeepSeek成功处理更大的请求，只能说明DeepSeek链路可用；不同模型导致请求历史不同，不能证明LongCat一定有大小限制、502或平台故障，也不能证明Agent已经恢复修复能力。
两次libunwind均未修改，已确认最终DSC SHA相同：`2f17e0ba5e8c8fe71ac721443e5cd9125b207401212e0ce8eee094b31981070f`；这只是同一原树源包的对照，各轮不同模型历史不是同一请求。cysignals和raa旧0.2.11＋LongCat未运行，不伪造两边配对。0.1.3与0.2.10同时存在版本差异，来源说明与本次实际结果分开。

## 费用和分支

本轮结算0.63511416元，新增未知预留0元。累计结算45.46210568元、预留8.344302元、可用46.19359232元；100元原账，旧记录完整不变。
仅提交到`experiment/evident-0.2.11-deepseek-target3`；`evident-baseline`继续保留0.1.3＋LongCat，远端31e7d00。旧LongCat未启动2例和旧0.2.10剩余19例不恢复。本次不是LongCat统一24例门槛验证，0.2.11仍实验版本。

## 下一步

三例诊断完成后停止，不扩大队列、不重复失败episode、不上传或替换基线。后续付费范围由用户另行明确。
如后续改进，应先根据成功API下的真实工具轨迹提出具体调查/编辑策略假设，再离线复现测试并另建冻结；不扩大轮数、不降低symbols或功能要求碰运气。本轮到此停止。
详细证据：[逐例结果](deepseek011-target3-v34-cases.json)、[费用及汇总](deepseek011-target3-v34-summary.json)、[轨迹](deepseek011-trace-cost-v34.json)、[原24例状态](deepseek011-original24-v34-status.json)、[交接](handoff-v34.json)。
