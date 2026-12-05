<!-- BEGIN GENERATED: harness-wake-capability -->
Source: `agent_wake` and `session_control` (`message_stopped`) in the engine's `runtime/harness/<harness-dir>/manifest.json`.

- `claude-code` — idle wake: supported (`Monitor`), subscriptions: interactive 30 minutes, headless 10 minutes (`timeout_ms`); re-arm the same tail on the expiry notice; timer wake: supported (`ScheduleWakeup`); message resumes a parked worker: claude-cli. Verified on claude-cli.
- `codex` — idle wake: none; timer wake: none; message resumes a parked worker: codex-cli. Verified on codex-cli.
- `cursor` — idle wake: supported (`notify_on_output`); timer wake: none; message resumes a parked worker: cursor-cli. Verified on cursor-cli.
<!-- END GENERATED: harness-wake-capability -->


# Steer — standing loop

On resume, reload this phase and reattach or re-arm the watcher. Read Live
Status first; fetch claimed contracts on demand through strategy.doc.get.
Preserve every claimed document's unresolved holds and obligations.

## 1. Plan, frontier, report

```text
yoke strategy doc get {SLUG} --project {_project}
yoke charge schedule --project {_project} --json
yoke steering report get
```

- Follow doc scope, priority and order; read status, claims and eligibility
  from the DB. Handle every finding per [fleet-findings.md](fleet-findings.md).
- Hold work with `yoke items freeze PREFIX-N`; abandon with
  `yoke items cancel PREFIX-N --reason TEXT`.
- Activation `GO` is a steering instruction, manual by design, not a missing
  automatic wake. An `activation` edge sends no go-signal; after its blocker clears, send
  `GO PREFIX-N` with `yoke say --item PREFIX-N --stdin`.
- If the doc's last curation date is absent or 7+ days old, ask the operator
  to run `/yoke curate`.

When the Test Machine lines need a different order, use the seat covering the
execution's project. Read each execution's position on its hosts in the fleet report.

```text
yoke test-machine queue place --execution ID --host H --position 1 --reason TEXT
yoke test-machine queue hand-over --from ID --to ID --host H --reason TEXT
```

`place` moves the execution before the waiter at that position on H across
all its host lines. A position beyond the end puts it last. `hand-over`
gives an unstarted reservation to an eligible waiter and keeps the former
holder in line.
Wait for any running reset or verify to finish before handing over the turn.

## 2. Messages

```text
yoke messages list --json
yoke messages get MESSAGE-ID
yoke messages acknowledge MESSAGE-ID
```

Read and acknowledge full messages; act, hold, or surface decisions this pass.
Reconcile the report's Questions waiting on you against chat each time you
report. It lists questions about the work your seat covers and the ones you
filed; questions from other hand-started sessions, whose operator answers in that
session's chat, never show. A question marked `unattended` waits for its document
seat. Withdraw a question that no longer needs an answer
(`decision-requests withdraw ID --reason TEXT`); when facts change, file a
replacement with `ask --replaces ID`. If resolve is unauthorized, answer on the
Inbox page. When a worker needs an operator decision, answer from standing
direction or file it for the worker with
`yoke decision-requests ask --session REQUESTING-SESSION-ID --key SLUG --question TEXT`,
naming the held item. Workers may finish without mail. Verify `DONE PREFIX-N` means terminal status
and the last claim released `completed`:

```text
yoke items get PREFIX-N status --json
yoke db read "SELECT release_reason FROM work_claims WHERE target_kind = 'item' AND scope::jsonb->>'item_id' = (SELECT item_id::text FROM item_refs WHERE public_ref = 'PREFIX-N') ORDER BY id DESC LIMIT 1"
```

## 3. Staff everything

Only this seat staffs work: [launch](worker-launch.md) every runnable,
unclaimed scoped item this pass. Vet any item you have not vetted yourself
before launching it.

For specs:

A post-deploy case names where its evidence lives: Command for controller evidence, a mission with no host to explore on the controller, a test machine with `fresh-host` for clean installs.

- Blocking cases create release preconditions: a throwaway walk to stop,
  a fixture PR to eject, or short traffic.
- Put real-event or long-wait evidence on the item: "record the next real
  occurrence", outside blocking QA.
- Split missions by machine for parallel host queues; order a small
  cross-machine mission after the single-machine ones.
- Seat-only commands: "seat does X after merge", never a worker step.

Take a temporary claim to write:

```text
yoke claims work acquire --item PREFIX-N --reason steering
yoke items structured-field replace PREFIX-N --field FIELD --stdin < CONTENT_FILE
yoke claims work release --item PREFIX-N --reason "steering spec write complete"
```

## 4. Vet before release admission

```text
yoke items detail get PREFIX-N --json
git -C {CHECKOUT} diff {BASE_SHA}...{LANDED_SHA}
```

Route problems to [rework](worker-launch.md#rework), keeping them outside release;
never select `merge_candidate_review`. Follow [release batches](release-batches.md),
including [manual-wake QA](release-batches.md#manual-wake-member-qa).
Failed QA: follow [failed item qa](../../../../docs/public/verification/failed-item-qa.md) for correction,
retained-owner waits and retesting.

## 5. Live status

After a change, refresh one section:

```text
yoke strategy coordination append {SLUG} --section "Live Status" --entry "{current status and next steps}"
```

Carry current seats, owners, blockers, next steps and operator actions.
As work lands, seek decisions that unblock the next set of dashes; when
the plan is clear, vet and file that set under the standing rules.
Stop: [close-out.md](close-out.md).
