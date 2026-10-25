# EvidenT 启动预检

## 已完成

- 原始 EvidenT 与 RPM 参考只读核对；提交及逐文件 SHA 见 source-manifest.json。原始目录干净。
- 共享仓库干净，switch main、pull --ff-only 已完成。起点 main 26b5725。独立分支 evident-baseline 只有本任务写入。
- 原生工作树工具因聊天根不是 Git 仓库返回 Not a git repository；改用 git worktree add -b。旧工作树保留。
- 固定 24 个 ID 与两个历史配置一致；两个方向各 12。每个原始附件及失败日志均已核验。在线公开 ZIP SHA 与本地相同。
- 当前官网提供 rc.2 Starter Kit；现有 rc.3 是相同入口合同、镜像摘要升级。已读本地指南及实际 bb help。源码在 work/repo，input 只读，output/agent-result.json，标准 src.main 入口。
- 深度读原始 client.py、server.py、merged_prompt_loop 和分析/检索工具。保留四类证据与完整替换。历史答案库默认关闭。
- DeepSeek 实际配置 deepseek-flash / https://api.deepseek.com；凭据存在，不输出。Responses 非思考配置，当前官方文档支持。
- 输入 2 / 缓存 0.04 / 输出 8 元每百万 Token；预留按无缓存高峰上界。总额 30 元，HTTP 不限，Token 无累计配额。首次真实请求前建立独立账本。
- WSL 与 Docker 可用，无运行容器或模型进程；只存在旧 tmux 服务。磁盘剩余 638GB。dpkg-source 可用，Windows Python3.11.7、WSL Python3.12.3。
- 最新 main 的 Linux 43 项测试通过。Windows 42 项通过，符号链接权限 WinError1314 一项失败；不修改旧 Agent，Linux 是链接验收平台。

## 进行中

- 离线开发可开始；付费计价与配置已备齐，待 Provider/预算代码验收后冒烟。
- 当前官方公开页面与 JS 已存入本轮 official 目录及 SHA 索引。浏览器工具两次选择页面超时；已有 Chrome 官方验证标签，但账号与任务列表尚未读取。

## 未完成

- 全 24 例完整离线依赖与架构构建环境尚未核验；开发闭环模式、轮次须在正式运行前冻结。
- 网页账号、团队、活动任务、当前数据集选择和上传权限未检查。不能宣称可上传。
- Agent 尚未适配，check/package/ready、真实冒烟和 24 例未运行。真实请求与构建均 0。

## 下一步

- 实现独立适配与回归。按同一决策循环接外部反馈，正式执行默认禁止内部完整构建。
- 冒烟后冻结可用模式；保存所有旧实验，不继承旧账本额度。
