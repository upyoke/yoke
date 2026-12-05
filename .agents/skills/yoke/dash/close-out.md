# Dash — close out

Close out with the same merge command, even after a queue landing; never write a terminal status by hand:

```text
yoke merge item ITEM --result "<result>" --verification "<checks/evidence>" --json
```

Delivery owes nothing (the `[close-out]` block says `work claim: released`): send no DONE, report what landed and end; the release closes the item. A claim the block names unreleased is yours to release.

Delivery owed: keep the claim and lane, send no DONE, and park whenever quiet:

```text
yoke sessions touch --mode parked --reason "awaiting ITEM delivery: deployment run, then post-deploy validation and the done close-out"
yoke qa plan partitions --item PREFIX-N --stage STAGE --deployment-run-id RUN --project P
```

Run command-only cases and launch free walks using [launch a walker](../../../../docs/public/verification/walking.md#launch-a-walker).
Read partitions again on walker reports and close out when the release and
its QA settle.

Rework after landing: register the fresh touch set (`yoke claims path register --item ITEM --paths ... --allow-planned`) when claims are selected, prepare the lane, then move back:

```text
yoke lifecycle transition ITEM --from LIVE_STAGE --to REWORK_STAGE --reason "required rework: <correction>"
```

Approval-on-done: wait for the owner's decision, then resume.

Report this session's guardrail denials (file feedback for any unrecorded):

```text
yoke events query --session SESSION_ID --event-name HarnessToolCallDenied --json
```

At a terminal status: report to `yoke say --steering`, then release a claim that remains:

```text
yoke claims work release --item ITEM --reason "Dash completed"
```

## Laneless

```text
yoke direct-workflow dash evidence ITEM --result "<finding>" --verification "<observed proof>" --no-changes --json
```

Then walk each declared forward edge to a terminal stage with `yoke lifecycle transition`. A lane with no changes uses `yoke merge item --no-changes` instead.
