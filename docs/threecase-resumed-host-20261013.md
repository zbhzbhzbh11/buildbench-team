# 固定三例宿主恢复离线验收（2026-10-13）

用户已授权：离线通过后，恢复新世代冻结、最多一次6 HTTP准备冒烟和原定三例。额度不增加。正式Agent保持0.4.12，受测提交572af2c9e216b8c53479d2d823f92e991368ceca，固定包SHA-256为301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f。算法、SYSTEM、知识库、模型账户和Validator未改。

新世代为`tmp/formal-threecase-eval-resume-20261013-01`。旧失败目录111文件和启动历史576文件保持只读。旧失败世代不能重跑。

## 本轮宿主修改

- 新宿主继承原registry字节、nonce、三例canonical工作区和模型账本路径，以及已用3/6构建前缀。先保存独占intent和canonical owner，再复制registry/meter；不初始化新零账本，不克隆新Case，不恢复额度。guard绑定owner、来源、路径和nonce，允许可信用量正常增加。
- 正式预检必须进程退出0且无超时。真实600秒超时杀进程产生无响应请求时，保存独立宿主终止证据并保留未知Token和费用预留；不能伪造Provider响应或Agent报告。非超时缺证据继续硬停。
- 候选原树和目标验证的摘要使用合同规定的`input/`源码范围。完整repo重放摘要另保留，根目录orig tarball修改仍拒绝。修复前会把完整repo摘要和源码摘要混用，原树和真实Validator前检均报错。
- 未闭合close阶段的候选成功不能计入已验证修复数。实际main、普通失败闭合、候选最多一次及100ms门禁保持。

## 实际离线验收

所有日志在仓库外`tmp/formal-threecase-eval-resume-20261013-01`，没有历史记录替代本轮运行。

| 验证 | Windows | WSL Ubuntu 24.04 | 退出码 |
|---|---:|---:|---:|
| 正式Agent完整回归 | 379，skip4 | 379，skip1 | 均0 |
| 宿主完整回归 | 237，skip3 | 237，skip16 | 均0 |
| 新继承helper定向 | 24 | 24 | 均0 |
| prepare/bind/guard真实临时集成 | 7 | 7 | 均0 |
| runtime定向 | 29 | 29 | 均0 |
| candidate定向 | 25 | 25 | 均0 |

Windows使用Python3.11.7，WSL使用Python3.12.3。Windows跳过POSIX权限/链接和Linux时钟行为；WSL跳过Windowsjunction和缺少pwsh的16项包装器fixture。对应行为在另一侧执行。定向数包含在完整回归中，不重复加总。

实际命令（仓库根目录或agent目录）：

```powershell
python -X utf8 -B -m unittest discover -s tools/tests -v
wsl -d Ubuntu-24.04 -u han --cd /mnt/d/竞赛/build-bench/buildbench-team --exec python3 -B -m unittest discover -s tools/tests -v
# Windows cwd: buildbench-team/agent
python -X utf8 -B -m unittest discover -s src/tests -v
wsl -d Ubuntu-24.04 -u han --cd /mnt/d/竞赛/build-bench/buildbench-team/agent --exec python3 -B -m unittest discover -s src/tests -v
```

实际bb命令由新世代`verify_offline.py`顺序执行，cwd为官方starter-kit：

```bash
./bb check --agent /home/han/formal-threecase-eval-resume-20261013-01-offline/agent
./bb package --agent /home/han/formal-threecase-eval-resume-20261013-01-offline/agent --output /mnt/d/竞赛/build-bench/工具/官方基线-rc3-source/starter-kit/dist/formal-threecase-eval-resume-20261013-01/my-agent-0.4.12.zip
```

二者退出0。61文件、723825源码字节、ZIP201449字节。新包SHA与固定包完全一致。固定Git源码、当前源码、新native快照、包内文件一致。包内没有密钥、账本或实验产物。

RED证据包含旧行为下继承失败、真实wire预检非零退出被误接受、真实transport超时无响应、未闭合成功被误计，以及含orig tarball的原树摘要和真实Validator前检失败。GREEN修复后全部通过。`offline-dispatch-GREEN-1.txt`的中间失败是新binding文件尚未落盘，后续完整集成已通过；保存不覆盖。

## 预算和真实验证边界

本离线阶段新增真实HTTP=0，目标完整构建=0。历史仍94 HTTP、797917已知Token、保守1.769378元、12次完整构建。原共享准备账本仍4/60 HTTP、0.076540元，剩56 HTTP/29.923460元。本次准备只允许一次最多6 HTTP/3元，不能把共享余额当成本次烟测额度。

三例每例12 HTTP/1元/80000 Token/600秒，合计36 HTTP/3元，各余额不转移。原树3/6已计数，仅余3次候选，每例最多一次，不重跑原树。固定三例和顺序不变：cysignals、libbpp-raa、r-cran-digest。

离线通过并不表示真实冒烟或Case修复成功。下一步本地提交新宿主后，以新世代执行prepare、冻结前30秒完整观察、freeze、冻结后30秒完整观察、0HTTP正式startup，再执行一次新准备冒烟。全部100ms门禁通过后才运行固定三例。硬停止则保留三个Case与全部失败，不自动重试。不开24例、不push、不运行bb ready或官方上传。

原有六组诊断纠错原生回放与level2压缩仍由固定Agent的379项回归覆盖。正式Agent身份不因宿主本地提交变化而改变。最终实测结论另保存仓库外报告，逐例保留模型终态和候选验证终态。
