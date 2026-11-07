# Prepared Unstarted R1 Recovery

`tools/evident_eval/hosted_prepared_recovery.py` adds a separate
`RecoverPreparedUnstarted(batch, approval_ref)` operator. It does not change the
frozen factory, original driver, Gateway, budget authority or an active run.
The operator only resumes the first real dispatch of an existing sealed R1.
It never deletes an intent, reparses/rebuilds source packages or adds a round.

`run(runtime, driver, action="plan" | "dispatch" | "observe")` acquires the original
nonblocking global dispatcher lock, predecessor/current partition writer locks,
and the task driver lock in that order. Occupied locks refuse immediately. Run
only after the active whole slice naturally releases its lock scope. A native
stage finishing is insufficient proof that the whole slice has exited.

Every action checks an explicit hash reference with schema
`buildbench-prepared-unstarted-recovery-approval-v1`. Required bindings are:

- `scope="same_prepared_R1_first_dispatch"`, `explicit_human_approval=true`;
- experiment/config/freeze, Case/task, `round=1`, full original request hash;
- Agent ZIP, model/budget hashes, unchanged runtime factory and native source refs;
- the original sealed v3 runtime review and this separate recovery source ref;
- original immutable `blocked` state snapshot, including the original reason;
- original stage intent, hosted intent, hosted preparation, preparation seal,
  native preparation/baseline refs, approved source tree hash and input materials;
- original collection ref (global lock and partition roots) and predecessor batch.

Exact field names are listed in `RecoverPreparedUnstarted._verify` and its fixture.
The original blocked snapshot must be stored outside mutable Case state before
approval. Both `runner_same_account_balance_unavailable` and
`runner_unreflected_account_commitments_exceed_cash` retain their actual meanings.
A newer balance GET does not identify the historic failure's underlying cause.

Before first execution, the existing workspace seal and native tree are verified.
Inside the native idle guard, the operator proves absence of local process/result
files, native stage directory and **all** matching native model intents, including
canceled records. A saved host recovery marker is insufficient to claim execution.
After an interruption before native dispatch, the same approved marker can resume
only after a fresh zero-launch proof. Once process/native/model evidence appears,
only ordinary observation is permitted. Unknown model/receipt state never replays.

`dispatch` archives the old block and creates immutable recovery markers before
normal `runtime.admit_agent`, `_start_gate` and `executor.execute`. Every existing
STOP, budget, same-account, valley-time, tariff and 1200-second gate remains active.
Admission refusals are appended with the exact returned reason and gate details;
the original blocked state stays unchanged while waiting. Repeating the same
approved operation requires no new per-case manual unlock when the shared balance
wait later clears. The Gateway owns any shared waiting/backoff policy; this module
neither sleeps nor probes provider accounts on its own.

A terminal outcome passes through the original driver `_finish`, ordinary runtime
observation, receipt checks and `RoundBatch._step` candidate archiving. The original
request and round remain unchanged. Repeated completion checks select the same
receipt without another Agent start. No official bundle or upload is produced.

The external CLI is saved outside Git at:
`测试结果/runner200-local-admission-recovery-20261107/recover-prepared-unstarted-v1.py`.
It validates its own SHA, loads the unchanged v3 loader, and compiles the new
recovery source under an independent module name. It does not amend the v3 source
seal. `--approvals` is a hash-bound JSON manifest with schema
`buildbench-prepared-unstarted-recovery-approvals-v1` and an `approvals` list of
individual hash references. A manifest can cover qtorganizer and kissat together;
there is no per-case interactive approval or repeated manual state reset.

Required CLI options are `--action`, `--batch`, `--expected-cli-sha256`, plus
`--runtime-review`, `--recovery-source`, `--approvals`, `--authorization` and their
`--expected-*-sha256` values (see `--help`). Root must prepare the current explicit
authorization and source/approval hashes. Running `--help` never loads a runtime.
The CLI takes the original locks before constructing the native runtime and stops
advancing the recovery cohort if a dispatched outcome remains unknown.

Free fixture verification:

```text
python -B -m unittest tools.evident_eval.tests.test_hosted_prepared_recovery
```

Fixtures deny network and subprocess calls. No live recovery is part of this test.
