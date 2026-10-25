# 实用预检实验脚本快照

这些是本轮独立实验及证据整理快照，不是正式Agent入口，不改SDK严格路径。Runner六个冻结版本、实际后续调度、安装集审计RED/GREEN与配置测试均按原字节保存。完整结果在仓库外，索引记录文件身份。

测试在WSL Ubuntu-24.04中运行，依赖tmp/replay-v28-run.txt指向已归档实验、原生Linux候选和已校验锁包。配置回归使用EVIDENT_PRACTICAL_RUNNER指定runner-practical-v6.py运行replay-v28-test-bootstrap-v6.py，安装集回归使用EVIDENT_INSTALLED_AUDITOR指定audit-installed-v2.py运行replay-v28-test-installed-audit.py。缺少这些真实证据时不能把空样例当测试通过。

不要直接重启已完成的调度或覆盖旧目录。新候选/环境先建立独立冻结；复用helpers前核对源码版本，保持源包/权限/链接/附件严格校验。该快照没有模型调用，不是通用自动化环境管理CLI。
