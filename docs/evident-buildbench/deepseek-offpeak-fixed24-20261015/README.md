# EvidenT 0.1.3 DeepSeek off-peak fixed-24 rerun

- Run: `evident-deepseek-offpeak-fixed24-20261015T111018Z`.
- Agent baseline: `8056ca4e78f1dd1fe65016e9621db643bcb63bbc`, EvidenT 0.1.3. The Agent ZIP is byte-identical to the baseline, SHA-256 `5dc5bf60502f12272d6b3045667b165fc825bbc9c41303481013466e10e3e62d`.
- This is the previously authorized off-peak fixed-24 rerun. All original 24 inputs and evaluation criteria remain fixed; the controller, repair tools, prompts, and build validation logic are unchanged. No partial subset is deliberately selected.
- The external experiment launcher configures the already-tested metered Provider adapter from `6df2b0a` for `deepseek-flash` at `https://api.deepseek.com/responses`, reasoning `none`. Only model transport and billing configuration is adapted at runtime; the baseline ZIP is retained intact. No LongCat fallback is configured.
- Official pricing was rechecked on 2026-10-15. Off-peak rates per million tokens are CNY 1 uncached input, CNY 0.02 cached input, and CNY 4 output. The allowed launch window is 2026-10-15 18:00 through 2026-10-16 09:00 Asia/Shanghai. The launcher rejects new reservations after that window, before HTTP.
- The original shared CNY 30 ledger remains in use. Before this run it contained 1,098 requests, CNY 23.03723944 spent estimate, no open reservations, and CNY 6.96276056 remaining. Historical entries are not revalued or reset.
- The previous fixed-24 stage was conservatively recorded at peak rates: CNY 11.01326384. Replaying its measured usage at off-peak rates estimates CNY 5.50663192; adding 20% contingency gives CNY 6.607958304, within the available balance. This is an estimate, not a guarantee of identical model usage or provider billing.
- Before each HTTP request the existing Provider reserves uncached serialized request bytes plus 8,192 overhead tokens and maximum output at the verified rates. Unknown usage retains its full reservation. Insufficient funds stop the queue; unfinished Cases remain recorded. Budget and window guards take precedence over completing all 24.
- Offline configuration validation passed ten checks with zero real HTTP calls. The real ledger's SHA-256 before and after was `111a4244eff01fe53192cb8998e011908f45bf29718c7faf788bd24eb7e3aab4`. Checks covered baseline identity, model, cost calculation, pre-request reservation, historical-record preservation, unknown usage, closed-window blocking, insufficient-budget blocking, ledger immutability, and configured credential availability.
- Status: the full 24-case execution was frozen at commit `646cd65b39aabb62d5f99399f59972608e785a66` and started at 2026-10-15 19:14:15 Asia/Shanghai. Results and raw evidence remain outside Git in `测试结果/evident-deepseek-offpeak-fixed24-20261015T111018Z/` and its independent WSL workspace. The active `evident-24` automation checks progress every 30 minutes without starting another queue.
- This task does not authorize an official website upload. The separate LongCat official Run `DV-20261015T105533Z-54379012` continues under its own monitor.
- `bb ready` has not been run. No claim of competition readiness or a success-rate improvement is made.

[DeepSeek official pricing](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

## Initial execution checkpoint

- Checked at `2026-10-15T11:16:43.8059992Z`: 22 new real HTTP requests; 1 terminal case results so far. The queue is still running; no final success rate is available.
- New measured usage: 254921 input tokens (231808 cached), 3751 output tokens. New settled cost estimate: CNY 0.04275316.
- Shared ledger: CNY 23.07999260 spent estimate, CNY 0.103059 reserved, and CNY 6.81694840 remaining under the unchanged CNY 30 cap. These are checkpoint values, not final bills. Historical records remain unchanged.
- The external budget and off-peak-window guards remain active. The monitor will finish the result, cost, artifact, and report archive after the queue completes or is stopped by a guard.
