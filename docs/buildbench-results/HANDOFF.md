# 交付与复现

分支：`feature/dual-score-ledger`。基线：`26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。阶段提交：`da714455ed5f3da14d251bc2934618940d85a69f`。最终提交及远端SHA记录在D盘交付目录的handoff.json，避免提交文件自引用其提交号。

代码入口：`python -m tools.buildbench_results`。配置schema与使用说明见本目录README及`tools/buildbench_results/schemas/`。没有第三方运行依赖。

完整交付：`D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/`。

- `主报告.md`：两份独立小实验的真实双口径、固定分母、截止时间及200例台账入口。
- `reports/`、`store/`：逐例JSON/CSV/中文报告、全部轮次、官网新旧回执与原始字节/哈希。
- `coverage/`、`coverage-store/`：200例覆盖盘点与待执行台账。明确“未形成统一200例实验”。
- `simulation/`、`simulation-store/`：模拟200例验证，不能作为真实成绩。
- `问题清单.md`、`issues-all.json/csv`、`excluded-from-current-experiments.json`：缺证、冲突和不能归入当前分子的记录。
- `测试报告.md`、`final-tests.log`、`reproduction-verification.json`：63/63测试及4份报告逐字节离线复现。
- `HANDOFF.md`、`handoff.json`、`reproduce.ps1`：裁量、限制、提交和复现命令。

一条离线复现命令：

```powershell
pwsh -NoProfile -File 'D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/reproduce.ps1'
```

统计截止：北京时间2026-10-26 00:52:57。Core/Digest为L=0/2、S=0/2、F=0、B=0、Q=2；Pilot为L=0/2、S=0/2、F=0、B=1、Q=1。旧本地构建成功和官网queued观察保留；证据不足、继承轮次和选包归属待核，不能把这些0/2当作完整最终修复率。E/T=0表示没有导入对应独立资格/可信最终结论，不代表没有可用路线。

材料任务目录已出现working版本，收尾核对尚无final handoff；按其FORMAT不正式导入工作版。官方200例集合身份和唯一性已经核对。后续正式材料或Runner输出到达时只读增量导入新快照，不混入旧实验分子。

裁量及影响：使用D盘隔离工作区；必需缺证保留Q；历史数据明确只读重算；只运行统计测试；材料工作版保留待定。详见execution-ledger.md及D盘HANDOFF。独立评审发现的问题已回归修复，无延期Minor。

没有执行Agent、模型、VM、真实构建、官网任务、bb check/ready或Smoke。正式Agent和演示Agent均未改动；原工作区仍在9cc4339及原分支，原两份未跟踪报告保留。未合并并行任务分支，未读费用账本或凭据。
