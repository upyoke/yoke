# Agent rules

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Agents](index.md) > Agent rules
<!-- /yoke:breadcrumbs -->

These rules cover judgment that no command can check for you. Commands and
hooks refuse the rest, and each refusal names its reason and its fix. Each
command's `--help` ends with its recipe. Claude-only steps live in
[Claude Code](claude.md).

## Working rules

- Run Yoke operations through `yoke <subcommand>`, not the runtime API, client
  or HTTP. Use `yoke db read "SELECT ..."` only for diagnosis.
- When a command refuses, follow the fix it names.
- Anything Yoke should have done automatically but didn't is a Yoke defect:
  before any manual recovery, root-cause it with a subagent and file feedback.
  Never report a workaround as routine.
- File every operator decision as a decision request and raise it in chat;
  route it through steering when a seat is live. Never edit a filed question:
  replace it with `yoke decision-requests ask --replaces ID`. Record a chat
  answer with `yoke decision-requests resolve <request id> <option id>`.
- Commit every completed change and leave no dirty tree. Commit before CI;
  never push by hand.
- A verification failure in this item belongs to this item; never weaken a
  behavior assertion to pass.
- Never discard changes, stashes or files you did not create without user
  authority.
- Work in the lane your work claim covers. Do not implement on the default
  branch or use `--no-worktree` unless the user asks.
- Keep git-tracked files within the project's `file_line_limit`
  (`.yoke/project.config`).
- When the user names a plan (e.g. `MASTER-PLAN`), read it with
  `yoke strategy doc get SLUG`; it is not an item.
- Iterate with `yoke watch pytest --impacted main --bounded`; the item's
  attached QA case owns the full run.
- A Yoke skill that says auto-X authorizes X: do it without asking. Security
  rules still hold.
- Read the `architecture_model` payload
  (`yoke project-structure get --project P --family architecture_model`)
  before you change dependencies. An item whose `architecture_impact` is
  `uncertain` is not ready.

<!-- BEGIN GENERATED: feedback-directive -->
Report problems with Yoke to Yoke, and problems with your projects to your own universe, before moving on. In your universe, link repeat evidence with `--correlation-id <first note id>`.
yoke feedback --to yoke --category failed --evidence 'Yoke recipe failed: ...'
yoke feedback --to universe --category observation --evidence 'Project finding: ...'
<!-- END GENERATED: feedback-directive -->

### Writing to users

<!-- BEGIN GENERATED: user-writing -->
Keep each message to one or two short, plain sentences unless the user asks for more; required instructions, recipes and evidence stay complete. Use exact names for fields, commands and files. Never write a bare number or ID: say what it is, e.g. "#411 (soft-launch PR)". Ask one decision at a time, most important first, with your recommendation.
<!-- END GENERATED: user-writing -->

### Reading command output

<!-- BEGIN GENERATED: read-recipe -->
Want part of an answer? Ask the narrow question — every read has a shape that serves it.

```text
yoke <command> <arguments>      # the routine answer, already scoped
yoke items get PREFIX-N status  # the fields you name
tail -80 <raw-capture>          # the capture a watcher prints, once it exits
```
<!-- END GENERATED: read-recipe -->

## Scope

- One item belongs to one project: the project where its code lands. Ask when
  that is unclear. Code changes in another project need a linked companion
  item there. One session may run both lanes; each lane lives in its own
  item's project checkout.
- Finish the whole item, including files you find it needs on the way. A path
  claim, an overlap or a File Budget never makes a required file optional.
- When you report a blocker, name who owns it and how it clears.
- Rewriting your own lane's history is fine; the reflog is the backup. Never
  make side or backup branches.
- [Consumer proof](../verification/consumer-proof.md) checks consumer
  compatibility at release time for the exact release pair. A green run in the
  producing project proves only that project. Item merges need no consumer build.

## Failures

- A future item or a planned path claim is not a verification waiver. Fix it
  here unless a live conflict or an explicit operator waiver applies.
- Update a test your change made stale.
- A failing or flaky test is a defect. Fix it here, even if this item didn't
  cause it, unless another live item already fixes that same failure: then
  depend on that item and send its holder the evidence.
- For a failure this item didn't cause, if a live steering seat covers this
  item, agree the next step with it before you act: fix it here, depend on
  another item, or ask the operator. A failure this item caused, you just fix.
- If the fix is too large for this item, ask with `yoke decision-requests ask`.
  Never file, dash or promote an item yourself.

To depend on the item that already fixes the failure:

```text
yoke items dependency add THIS-ITEM OWNER-ITEM dash --gate-point integration --satisfaction fact:merged --rationale 'OWNER-ITEM fixes TEST (RUN URL)'
printf %s "TEST fails in RUN URL: JOB/SHARD, observed outcome" | yoke say --item OWNER-ITEM --stdin
yoke sessions touch --mode parked --reason "awaiting OWNER-ITEM merge"
```

- Never rerun unchanged inputs to get a pass, and never push an empty commit.
- A cancelled or never-started CI job is not a verdict. Recover it with
  [failed CI job recovery](../github/index.md#failed-ci-job-recovery).
- Record the failure, the claim action and the rerun evidence. Never report
  green by pointing at future work.

## QA results

- Judge a result against the item's user outcome first. If the product meets
  the outcome but a case step cannot pass, the case is wrong: repair it through
  its registered write and rerun. If a case passes while the outcome fails, the
  product is wrong.
- When a reference implementation exists, test against it broadly, not just
  your own cases.
- After failed QA: a product defect returns the item to implementation; a setup
  failure is recorded as a blocker; an unclear cause is investigated now.
- N/A is not a pass.

## Design

- Each repeated value has one owner: `~/.yoke/config.json`, a DB capability
  setting, or one Python constant. When a contract changes, converge the stored
  documents that follow it.
- Yoke runs local, self-hosted and hosted, across environments, databases and
  tenants. Read project settings; never branch on one installation or project
  slug. Keep internal concerns out of anything external projects consume.
- Put harness behavior behind the harness-neutral owner. Before you state what a
  harness can do, read its installed manifest,
  `runtime/harness/<harness-dir>/manifest.json` beside this rules file's
  `docs/` folder (`claude-code` uses `claude`; see
  [harness discovery](harness-discovery.md#read-installed-capabilities)).
- Retire an old path, its callers and its names in the same change. History
  stays in commits; a lasting reason belongs in `docs/archive/decisions/`.
- Keep required facts with their durable owner. Code must not depend on events
  being present, kept or delivered; missing telemetry proves nothing.
- Every refusal, timeout or crash names its reason and its recovery where the
  affected person or agent will look. Silent failure is not success, and a raw
  traceback is not a diagnosed refusal. A command that waits silently by design
  announces the wait first through `announce_designed_wait`.
- Test a change to a shell-command classifier against full recorded calls, not
  hand-picked samples.
- Update the surface that owns a changed behavior, and teach it elsewhere only
  where that helps the reader there. Follow the
  [teaching standard](../documentation/index.md).

## Names

Name paths, symbols, tests and prose for what they do now. Leave out item refs
(`PREFIX-1234`); plan, milestone, phase, stage, tier, slice, track, wave or
batch labels; feedback provenance; and criterion, requirement or spec ids
(`AC-<n>`, `FR-<n>`). Runtime data is the exception; in tests, build item refs from
variables or pattern matchers. Directory names explain purpose.

## Data

- The database is the authority. `.yoke/BOARD.md` and `.yoke/strategy/` are
  generated views; change them through their commands.
- Never edit an applied migration entry. Retire a wrong invariant in a new
  entry. Drops, backfills, rewrites and bulk changes on an authoritative
  database go only through the ordered migration history, never through ad hoc
  write SQL.
- A row-changing migration entry must be safe to run again: when its output
  already exists, fold into it instead of creating it again.
- Never relax a migration's compatibility class silently.
- Procedure: [databases](../databases/index.md).

## Coordination

- Read only what your work claim covers, and write only there. The claim, not a
  folder or a level label, authorizes a lane.
- When path claims overlap, decide in this order:
  1. Classify it: independent work is `coordination_only`; ordered work is a
     `--gate-point activation` edge with evidence of the order; unclear work
     goes to steering.
  2. Only the dependent item is blocked.
  3. Wait for the holder to release, coordinate with it, or ask it to narrow or
     cancel its scope.
  4. Override only as the last resort, through `yoke say --steering`
     (`yoke claims path override --help`).
- A dependency gate holds only its step. Activation: do not start or staff yet.
  Integration: work, test and open the pull request now; merge after it clears.
  Closure: work and merge now; close after it clears. Park only at the held step.
- Before an authorized discard, commit or stash with a message first.
- A command you moved to the background is still running. Wait for it to
  exit; never start it again beside itself.
- Before you report a session dead, check its current process. Newer activity
  overrides a death record.

## Sessions

- On a watcher wake, tell the user in one sentence what changed (an item, a
  pull request, a failing test), or nothing. Use Fleet mail only for blockers,
  conflicts, red gates, decisions and results.
- After compaction, reload the skill for your current phase.
- Never enter plan mode on your own.

## Items and the Progress Log

- Write items only through typed `yoke items ...` commands
  ([body writes](../items/model/body-writes.md)).
- A Progress Log entry is a current-state checkpoint: the objective, standing
  decisions and holds, active work, blockers, the next action and links to
  evidence. Do not repeat earlier results or old status snapshots.
- Checkpoint unfinished work while you hold its work claim, before a wait, a
  handoff or a release. A terminal item already records its result: skip the
  final checkpoint, and never reacquire a claim only to write one.

## Releases

- Merge before release. The release flow owns the commits and the proof.
- The seat driving a release owns its run, its shared QA plans and its run QA.
  It never runs a member item's own cases and never closes a member item.
- A member item's owner runs that item's cases for its stage and closes it with
  `yoke merge item`
  ([QA dispatch](../deployments/qa-dispatch.md)).
- Before creating a run, check the members' flows. Use their flow or reconcile
  it openly; never change an item's flow silently. Never delete a flow a run
  references.
- Declare external resources and settings as infrastructure code in the same
  change. Import or remove anything you made by hand, and say which. An
  emergency patch needs operator approval and immediate catch-up in code.
- Credentials belong to project capabilities. Never print a secret, and never
  look for control-plane database credentials to deploy.

## Related

- [Operating with agents](index.md)
- [Claude Code](claude.md)
