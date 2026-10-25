# EvidenT 本地—官网预测校准v23

本轮完成历史身份核查、对照统计门禁、差异定位和后续样本预检。没有新增模型调用、官网任务、上传或Smoke。当前仍不能宣称本地结论可普遍预测官网。已有严格路径仅libunwind历史021同源包正例支持，测试行为尚有差异；其余Case仍需按逐例证据校准。

[24例台账](calibration-ledger-v23.md) · [逐候选证据JSON](calibration-pairs-v23.json) · [分母和分组统计](calibration-summary-v23.json) · [分类差异与日志行号](calibration-findings-v23.json) · [环境三个维度](calibration-cases-v23.json) · [替代环境独立记录](calibration-alternatives-v23.json) · [后续精确样本](calibration-future-samples-v23.json)。

|同候选历史判定|条数|
|---|---:|
|本地通过／官网通过|45|
|本地通过／官网失败（含2超时）|7|
|本地失败／官网通过|1|
|本地失败／官网失败|5|

分母58条有效任务—候选观测，55份不同Case内候选，覆盖21/24独立Case。50/58一致（86.2%），7/52本地通过在官网失败（13.5%）。这是历史不同验证器/环境/模型的描述性统计，样本相关且经证据筛选，不能当作当前验证器准确率或未来保证。145条Case记录中87条排除：86条未绑定实际构建候选或无有效构建记录，1条本地环境错误；另4条早期任务表线索等级3不入分母。原树fallback与失败候选不同，未构建也不是双方失败。

本过官失7条集中在4个Case：pyfftw两份候选官网4小时仍在测试，资源、CPU、仿真及全任务时钟原因未知，不能按时间比推断；esbuild两份在官网Go1.18 lfstack.push invalid packing，具体地址空间/仿真条件未知；sedlex两份是依赖对象格式差异；eegdev一份官网gcc拒绝-fno-cf-protection，构建参数与编译器组合不同，缺精确配置，未恢复完整因果。

sedlex新增离线证据：本地旧环境libjane-street-headers为0.16.0-3build2，官网及锁定依赖为0.16.0-3。重用已校验DEB，提取cma/cmxa的030对象格式；锁定OCaml4.14.1工具含031格式，离线目标架构对象读取明确报Wrong magic number，与官网cma/cmxa报错吻合。这是依赖ABI探针，不是完整Case构建或环境放行。不能用升级依赖后通过代替官网锁定环境。

本失官过仅旧DeepSeek012的v2ray：本地缺qtls-go1-18，而官网同候选构建并通过相关测试。全部锁定DEB后来已补齐，但该Case缺精确buildconfig，尚未全链校准。

双失败5条中：两份lib2geom的首错及失败测试分别一致（LongCat23/24、DeepSeek013为22/24）；LongCat sedlex两边同为Dune scope包名错误；DeepSeek013 core两边同为symbols消失，仅确认类别，未逐个比全部导出；DeepSeek013 esbuild则本地先在Node/Wasm fs兼容失败，官网先在Go runtime失败，不能只凭都失败宣称环境一致。

历史缓存误报另列，不混入上表：旧012 core和raa使用残留/build/repo，core执行了缓存中的-c0，raa产出了core包。两条旧成功证据作废，原回执不改。7个旧immutable镜像的只读探针确认仅该缓存存在/build/repo。当前已有独立构建目录、Source/Version/架构/产物校验和最终源包路径；本轮130项宿主回归全部通过、0skip，含真实Docker缓存污染和源包交付测试。没有重复改动已修好的缓存机制。

新增calibration统计模块及9项RED→GREEN测试，禁止把unverified、系统错误、fallback或身份不足算作匹配失败；重复候选与独立Case分别计数；质量hold不覆盖已知官网构建通过。新工具只整理证据，不改变严格构建门禁或Agent策略。Agent未变，仍0.2.10；原97项Agent测试证据复用。

libunwind任务DV-20261016T145519Z-5ceb3e61仍采用已归档1/1通过回执，未重投。上传ZIP9656b569…48a9c、DSCc2057209…cee5只证明历史021候选。39个测试名称相同：本地32PASS/5SKIP/2XPASS，官网35PASS/2SKIP/2XFAIL；ptrace三项在官网执行通过，两项SVE结果由XPASS变XFAIL。包验收双通过不等于测试行为相同，也不证明029/010能生成同修复。实际CPU、capability、仿真和资源未公开，不猜配置。[逐测试对照](calibration-libunwind-tests-v23.json)。官网新任务4小时包含准备，旧任务保留预算；本地子进程计时排除了部分准备/收据步骤，仍不匹配，不用队列时间当构建时间。

最终交付严格链保持：原始输入及候选→源包导出→DSC/附件校验→Linux原生目录干净解包→锁定目标OBS构建→包自身测试→目标产物身份→独立质量审查→可追溯回执。源码包、构建/测试验收和额外ABI/功能质量是不同字段。LongCat core的-c0官网通过仍保留，ABI质量扣留；不删除symbols、不弱化测试或静默忽略MonoON。

本轮新样本预检曾在/mnt/d解包，所有文件被DrvFS显示为可执行，完整树模式检查拒绝。原失败证据保留。改用Linux原生目录解包后，core和popgen的DSC、所有文件字节/类型/执行位/链接及完整树SHA均与029原构建收据一致。没有忽略执行位来消除差异；该问题发生在本轮预检存放位置，既有正式构建原本在Linux原生目录。

精确材料仍官方3/24齐备，RISC-V6为本地限定等级；其余21份buildconfig及kdsoap/xsimd两份manifest仍缺，24例DEB全校验不变。当前Matrix下载页、动态脚本、6个已知版本目录及SHA元数据均与已有快照相同；大environment.json只HEAD，保留旧完整哈希，不声称重哈希。官方两个Git HEAD未变；部分GitHub API仍403，最新可读BuildBench release列表仍rc1—rc3。未重下大包。digest期望2a868804…e7778仍未取得；已有Mantic和Noble两个配置内容确有Preinstall/Order/t64宏等差异，但缺少期望文件，无法确定它与期望内容的差异。严格路径仍拒绝SHA不符，未改官方期望SHA。

替代环境是历史APT执行记录的独立配置/证据引用，记录镜像、安装包清单、入口和差异。本轮未重新跑这些全构建；有历史成功/失败对照仍不能把新宿主标为已校准。无实际执行收据的替代配置仅标线索，不标可运行。21例的替代路径不解锁付费修复。

当前不需要为增加样本数重复上传sedlex/esbuild/eegdev/pyfftw或历史libunwind；先用已有官网结果做本地重现。若后续要校准当前严格路径另外两例，已准备1个任务含core、popgen两个负对照；确切包SHA968ae1ae4f24b6de4fff26ce2ab9dcf9405f662724d9dbc499a3b979ee529fd9，533357字节。预期分别在12/2个历史导出缺失处失败；需要官网给源包接收、canonical repair、依赖预检、symbols首错、产物和各阶段时间。它们不能代表21例配置、CPU/仿真或RISC-V。这里只准备，无上传。用户后续安排官网校准才执行；最终参赛确认仍由用户决定。

累计42.86559960元，未结算0，剩余57.13440040元，上限100元；本轮新模型费用0。029统一2/9、010定向1/2结果保持分开，未新增Agent修复结果。环境放行仍9/30，没有统称全部对齐。

下一步：优先把sedlex锁定对象ABI、v2ray缺包、eegdev参数、esbuild运行时和pyfftw计时分别带入独立替代环境实验；保留严格路径不变。需要组织者的信息是21份精确配置与两份manifest公开路径、实际CPU/仿真/cgroup条件、完整阶段计时和首错日志，尤其是pyfftw超时前测试进展。离线能做的分析不等待这些材料。
