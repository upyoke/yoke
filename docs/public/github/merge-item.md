# Merge an item

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [GitHub](index.md) > Merge an item
<!-- /yoke:breadcrumbs -->

`yoke merge item` lands a verified item lane under the project's merge
policy and records close-out evidence. It is the close-out entry point for
a merging Dash item.

## Check readiness

```text
yoke merge item PREFIX-N --check
```

This read reports landing blockers and their recovery without landing.
Readiness covers the workflow stage, work claim, committed lane, integration
dependencies, required QA, post-deploy QA answer, candidate review, new
[architecture edges](../projects/architecture-model.md#merge-gate-and-baseline),
and merge policy. Fix each named blocker before retrying.
A draft landing PR is ready to land: the report says `mark PR N ready for review`
under `merge_will`, and changes nothing.

## Land and record evidence

```text
yoke merge item PREFIX-N --result "What changed" --verification "Passing evidence"
```

The merge marks a draft landing PR ready for review before arming, enqueueing,
or merging it. If GitHub refuses, `pr_ready_for_review_failed` names the reason
and recovery; no arm, enqueue or merge follows that refusal.

Provide concrete result and verification text. `--verification-status`
accepts `approved`, `completed`, `passed`, or `satisfied`.
Read `yoke merge item --help` for target and pull-request options.

Before checking readiness for a merge, Yoke records the selected local lane’s
current HEAD if it differs from the recorded candidate. If recording fails,
fix the reported cause and rerun the merge. The read-only `--check` reports both
commits when the lane head is stale.

For a standalone landing with declared `ci_workflow_file`, retry the same
command after fixing post-push CI. Without that declaration, observed push
runs (including failures) are receipt evidence with a warning and do not gate
close-out. An unreadable declaration retains the CI gate.
Yoke checks the landing commit again before close-out, including when it already
landed. A new lane correction is recorded, verified and delivered again.

## Choose the route

A project that declares the merge queue lands through the queue. Every other
landing asks one resolver per repository, each time, and remembers nothing:

- Review when you pass `--pr`, when private `.yoke/project.config` sets
  `always_send_to_review=true`, or when the target's branch policy requires
  it: a GitHub ruleset with a pull-request rule, classic protection on the
  branch, or a GitLab protected branch nobody may push to. Yoke opens the
  review through its GitHub App; where the App does not reach the repository,
  `review_route_unavailable` changes nothing and names `gh pr create`,
  `glab mr create` and a manual merge.
- Otherwise push directly: the policy allows it, the checkout has no remote,
  or no sign-in can read the policy.

A direct push builds the merge on the freshly fetched target without checking
anything out and pushes that commit to the target branch. Your local default
branch fast-forwards only after the host accepts it.

- `merge_target_moved`: the target moved during the push. Nothing changed.
  Refresh the lane, re-verify and rerun; an advance made only of release pins
  is rebuilt automatically.
- `direct_push_refused`: the host refused the update. Its own message is
  shown and nothing changed locally. Rerun with `--pr`, open the request with
  `gh` or `glab`, or merge it on the host yourself. Yoke never switches to
  review on its own. Hosts other than GitHub and GitLab with protected
  branches are not supported for delivery.

Clone, fetch, push and the policy read all use the same sign-in, set on each
command and never written to Git config: Yoke's GitHub App where it reaches
the repository, else `gh auth git-credential` or `glab auth git-credential`
when that tool is signed in to the host, else your own Git configuration.

A queued landing can return `landing_pending=true`. Keep the lane and
resume the same command when its landing notice arrives; see
[Merge queue landings](merge-queue-landings.md).

## Read the outcome

The returned `status` and `release_wait` describe what remains.
An item owing delivery can stay at release. Follow the returned claim,
parking, and QA instructions; steering batches deployment runs.
An item owing nothing can close through its remaining declared stages.

Use the same close-out command after a landing notice, with the result and
verification flags. A bare lifecycle transition cannot replace the merge
receipt and close-out evidence.

A Dash that never needed a lane uses the no-change evidence route described
in `yoke merge item --help`; an absent lane alone does not attest no changes.
