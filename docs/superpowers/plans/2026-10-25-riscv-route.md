# RISC-V development route plan

Scope: after completed Ectrans terminal only. Zero Agent/model/website. Ubuntu x86 VM UUID b301e837-8728-4be3-9da0-4c937104889c / Engine a753db3b-e459-4c71-83da-b10b1b552e16. All files D or its VHDX. New D clone latestmain26b5725, feature/vm-riscv-route; old repair54c7851 kept immutable.

1. Inventory signed Ubuntu QEMU package, exact hash/version and per-architecture registration/config; preserve current ARM handler. Hold canonical VM serial lock and check idle/resources before mutation.
2. Minimal cross-toolchain installation only if apt trusted policy/simulation permits no removal or upgrades; no replacement Case deps or image. Freeze QEMU CPU rv64, compiler march rv64gc/mabi lp64d, jobs1, per-command finite timeouts and minimum D20GiB/guest15GiB, memory host4GiB/guest2GiB.
3. TDD small standalone probe/guards; native compile/link/run static/dynamic/shared-library/thread/fork and actual interpreter proof. Add only riscv64 registration if necessary, snapshot rollback; never native x86 handler. ARM handler/interpreter hash unchanged. Check existing Core/Digest/Ectrans configuration hashes and relevant free archive regression.
4. Exact historical full Case requires available exact image and source/candidate identities, jobs2/internal1800/outer1920. Old Engine not running, no portable archive found, current VM only ARM image593. Do not start old Engine, fabricate a Runner config, or claim official alignment. Prefer uhub (wlrctl historic nocheck source unexplained); record full-build/Runner/website gaps.
5. Save evidence and own handoff namespace, update external progress before commit, ordinary push. Split conclusions program route / historical Case replay / website comparison. Stop without paid work.

Design decision: use standalone native probe, with Windows retaining script/receipts/archives. Existing frozen54 transport only stages/calls native code; no Agent imports/requests or changes to previous Runner instances. Existing program probe cannot qualify a Case route.

## Execution ledger

- Native baseline: only ARM handler present, no RISC-V compiler; oldEngine processes andpipe absent. No matching historical portable image.
- First readonly plan assumed /usr/share/binfmts; actual Ubuntu config is /usr/lib/binfmt.d. Preserved failure log, corrected based on dpkg files before any registration.
- Trusted22 package download/install completed once, versions/SHA and old package rows verified. Installer retired, not reusable; its timeout descendants are a documented unqualified boundary, no repeat.
-14 offline tests GREEN, review RED/GREEN preserved. Static QEMU path, loader, PID race/group cleanup, strict OPF checks corrected before actual probe.
- First basic probe compiled once and passed dynamic.so/TLS/float/thread. clone3 ENOSYS retained.
- Exact Ubuntu riscv64 config registered once under serial guard; ARM unchanged. Existing compiled ELF fork/exec passed with actual parent/child interpreter evidence; no rebuild.
- ARM593 minimal runtime regression and old Core/Digest configuration/Agent ZIP/Ectrans archive admission checks passed; idle terminal.
- Full uhub Case and Runner blocked by exact image/material gaps, not mechanically retried or replaced. No Case/Agent/model/website calls. Program route is a limited positive conclusion; historical Case and website remain unqualified.
