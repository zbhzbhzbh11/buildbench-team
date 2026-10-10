# cysignals 前置失败取证

本轮状态为 unresolved。已经取得当前提前失败的具体用例，尚未证实造成计时异常的系统原因。未修改原树、数据集或 doctest 条件。

## 观察事实

旧成功控制与最近失败控制的源树、镜像、安装包清单及四项工具链摘要相同。Ubuntu 20.04 amd64，Python 3.8.10、Cython 0.29.14、help2man 1.47.13，CPU 2、内存 4 GiB、进程上限 1024。初始数据集日志为 help2man 1.47.12；这个差异没有证明更早的 doctest 失败来自依赖漂移。旧容器已清理，旧 bare 的具体失败不可恢复。

调用链是 debian/rules → check-doctest → python3.8 -B rundoctests.py → 每个 pyx 的 multiprocessing 子进程。失败子进程调用 os._exit(23)，不刷新缓冲输出。离线回归证明相同失败信息在默认缓冲下丢失，PYTHONUNBUFFERED=1 可保留；退出码均为 23。宿主只增强采集，未更改判断条件。

新诊断构建和 final-1 都运行 bare/pari doctest 与 example，然后停在 override_dh_prep-indep 的 help2man --help 故障。final-2 的 bare 测试通过，pari 在 src/cysignals/pselect.pyx:98 失败：

```text
Failed example: (0.9 <= t <= 1.9) or t
Expected: True
Got: 2.0695557594299316
```

这一用例先安装无操作 SIGALRM 处理器，设置 1 秒 alarm，再调用 interruptible_sleep(2)。实际总耗时超出原断言上界。原 rundoctests.py 的失败分支决定子进程退出 23；本次完整构建未观测每个子进程的 pid/exit，不能把代码推断写成直接观测。整个构建退出 2，未验证状态，清理成功。

7 次定向观察都计量并保留。第 1 次观察器错误打印嵌套 Process.join，制造了 pselect.pyx:310 假失败；已标记无效，不作为源包根因。修正为仅外层父进程输出后，5 次 bare、1 次 pari 均通过，每个原 doctest 子进程退出 0。包含一次缓冲模式对照。实际模块均来自本任务 build-bare/build-pari 下的 Python 3.8 amd64 扩展；允许名单环境与解释器信息在 directed-*.log。它们不能推翻 final-2 的真实失败。

final-1 与 final-2 是两个独立可信归档解包目录和不同计量 attempt。源树、候选、配置、镜像、安装包、工具链与实际环境摘要完全相同，停止阶段却不同。由此触发提示词“两次控制无法稳定复现”的停止条件，不选择通过的构建。

## 已证实与未证实

- 已证实：输出缓冲会隐藏 os._exit 失败信息；当前 pari 提前失败来自原计时断言；同一冻结环境有不稳定结果。
- 未证实：旧 bare 失败是否也是同一用例；SIGALRM 是否被调度延迟、CPU 配额或 WSL 宿主负载影响；放宽 CPU 限额是否恢复稳定。
- 没有证据支持升级 Python、降低依赖版本或修改原测试。没有实施根因修复方案，0/3 个修复假设被消耗。

## 下一判别实验（本轮未执行）

假设：相同库下，主机调度或 CFS 限额导致计时断言偶发越界。支持：真实 t=2.069556，多个干净构建及定向观察在同库下通过；反证：没有失败当时的 CPU throttle/调度/信号时间线。

先给定向测试增加只在父进程/外部采集的 monotonic、CPU quota/throttle 与资源证据。若能观察关联，再以 CPU 限額作为唯一变量验证，保留原测试预期、源输入、镜像和依赖。未经新授权不执行；不以修改 1.9 秒上界或跳过测试解阻。
