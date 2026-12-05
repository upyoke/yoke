# Dash — merge

Land clean HEAD; Effective item QA passes count. Never hand-merge, force-push or bypass CI. Print the wait shape, then run it once:

```text
yoke watch merge --print-streaming-pair merge-item -- ITEM --wait --result "<result>" --verification "<proof>"
```

- Follow the printed `wait_mode`: `in-turn` holds this turn until the command exits; a handed-back call still runs; keep reading it. Relay-launched, it exits with `landing_pending=true`: report the PR and the pending landing, stop. The landing notice wakes you to rerun.
- `integration_dependency_blocked`: the merge opened and recorded the PR it printed; checkpoint, park naming the blocker, rerun after it lands.
- Candidate review pending: report the request id and wait.
- Exit 0 is not done; read the `[close-out]` block. Exit 9 names its recovery; a red check or failed QA case means fix, commit, rerun. Wait budget exhausted: checkpoint, park, keep the claim.
- With a PR, hold before correcting: `yoke github merge-queue hold ITEM --json`.

The merge waits for the merge lock itself and prints the holding item; do not park on it. Exit 6 means the wait hit the lock TTL: checkpoint, park naming the holding item, keep the claim, rerun after it lands. A `merge_target_moved` caused only by release pin commits recovers by itself; any other `merge_target_moved` means refresh the lane and rerun.

Selected deployment: `yoke merge item ITEM --skip-status --json`; follow [deployments](../../../../docs/public/deployments/index.md). A steering-batched worker starts no run.

`--skip-status` postpones only `done`: the item still moves to `release` and its work claim is released. Merge each step of multi-step work as its own item.

Next: [close-out](close-out.md).

Failing or flaky tests: [failures](../../../../docs/public/agents/rules.md#failures).
