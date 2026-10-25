# EvidenT 本地修复评估交接v22

0.2.9统一基线完成9/9，有效2/9（wlrctl、hexyl）。0.2.10新冻结定向完成2/2，有效1/2（asmixer）；libunwind仍未形成修改。两组不能拼成同版本9例通过率。

完整逐例结果：[029九例表](status-v19.md)、[029完整CSV](uniform029-cases-v19.csv)、[010定向CSV](targeted010-cases-v21.csv)、[010详细JSON](targeted010-summary-v21.json)、[30例JSON](scoped-status-v21.json)、[30例CSV](scoped-status-v21.csv)。源包和逐例证据索引在对应表及JSON中。所有模型调用都是本地个人DeepSeek deepseek-flash/Responses，显式development并使用构建反馈，不等同正式无反馈运行。

|版本与范围|实际完成|有效修复|个人HTTP记录|新费用元|源码/宿主冻结|
|---|---|---|---|---|---|
|0.2.9统一9例|9/9|2/9|183|3.82949624|Agent a6c37e7，宿主f82a457|
|0.2.10定向2例|2/2|1/2|31|0.43602868|Agent/宿主4724a6b|

与历史混合冻结的6份有效候选相比，029的wlrctl、hexyl保持有效；libunwind、asmixer、OQS、RandomFieldsUtils这次未复现历史有效结果。core/popgen/ayatana仍未过质量要求。010的asmixer从029损坏quilt源包恢复为修改已应用Makefile并实际构建通过，libunwind没有改善。这些是各次冻结的观测，不作单因素统计因果结论，也不把历史候选加载成新产出。

本轮修复：一次有界编辑参数更正；显式功能被dependency_FOUND条件静默跳过的质量漏报；通用quilt应用树编辑指引。新增9项回归RED到GREEN，完整Agent97/97和宿主121/121无skip。实际ayatana坏候选被新规则识别；029原始自动通过与人工扣留同时保留，不计有效。CMake检查是保守模式审查，人工功能与ABI审查仍必要。作者自审，未宣称独立审查。

010 asmixer只改Makefile，移除强制__i386__并补_DEFAULT_SOURCE；DSC、源附件、干净解包树、最终ZIP及实际构建身份核对一致，RISC-V ELF64/lp64d及-h检查通过。没有完整GUI/音频会话验证。029 wlrctl另验证当前候选65536对乘2字符符号模式；hexyl的异架构ELF测试夹具原样保留，目标CLI检查通过。没有关闭测试、放宽断言、删除symbols要求或接受关闭显式MonoON。

失败根因与下一步：libunwind三次尝试仍在诊断后finish，应先离线验证跨尝试诊断记忆和动作预算；core只改已应用patch元数据，实际仍缺12个历史导出，popgen仍缺2个导出，应研究源码级实例化/ABI证据；OQS仍先报SIKE P503 NWORDS_FIELD缺失，应补完整架构字长分支并保留算法；RandomFieldsUtils编译后加载仍要求SSE，应验证非x86通用初始化路径；ayatana需要尊重MonoON及对应依赖，不能用条件跳过伪装成功。没有新假设时不再付费重试。其余21例仍缺精确buildconfig，kdsoap/xsimd另缺manifest，不进入付费修复，也不算模型失败。

累计费用42.86559960元，未结算预留0元，授权账内余额57.13440040元，上限100元不重置。本轮两阶段新增4.26552492元。官方接口只做离线模拟；无官网模型调用、上传、Hosted Smoke或最终参赛确认，不等待502。历史025资格和libunwind021官网源包通过仅保留原身份，不转移给当前ZIP。010本地rc4 check/package通过，bb ready未运行，不称ready。

环境放行仍为官方3例加本地RISC-V6例，共9/30，等级和已知计时/资源/仿真差异保留。当前源包、构建和费用身份链可核验；本轮约定的本地基线、机制修复和定向评估已完成，不代表全部环境对齐或所有Case修复成功。

元数据澄清：v22更新handoff顶部当前Agent说明为010定向2/2完成、1例有效。v21逐例结果、费用和源码冻结均未改变，原快照保留。本次没有新增模型调用或重跑。
