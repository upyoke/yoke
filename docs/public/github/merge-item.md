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
For a queued landing, a draft PR is ready to land: the report says
`mark PR N ready for review` under `merge_will`, and changes nothing. For a
review landing it says `wait: PR N is a draft`, because the person who opened
the draft marks it ready.

## Land and record evidence

```text
yoke merge item PREFIX-N --result "What changed" --verification "Passing evidence"
```

A queued landing marks its draft PR ready for review before arming or
enqueueing it. If GitHub refuses, `pr_ready_for_review_failed` names the
reason and recovery; nothing is armed or enqueued after that refusal.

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
  review with the repository's own sign-in (below). With no Yoke App, `gh`
  or `glab` sign-in, `review_route_unavailable` changes nothing and names
  installing `gh` or `glab` or merging on the host yourself.
  If Git tracks `.yoke/project.config`, commit `always_send_to_review=true`
  or pass `--pr` for each item.
- Otherwise push directly: the policy allows it, the checkout has no remote,
  or no sign-in can read the policy.

A direct push merges the freshly fetched target and runs the checks in the
item's lane folder, on a detached HEAD, and pushes exactly the commit it
checked. Until the host accepts that commit, your main checkout is not
touched (nothing is checked out or committed there) and the lane branch does
not move. Afterwards the lane returns to its branch, and your local default
branch and the lane branch fast-forward to the landed commit. "Nothing
changed locally" covers the main checkout and the final local result, not the
lane folder's files while the merge runs: after a refused push, a failed
check or a moved target, Yoke puts the lane back and verifies that its
branch, head and status match the start. Two remote-tracking refs can still
move: the fetch before the merge updates `origin/<target>`, and publishing
for CI updates `origin/<lane>`. A refusal moves no ref: after
`merge_target_moved`, Yoke reads what landed without updating
`origin/<target>`. The lane needs its own folder, and Yoke commits
nothing for you first: uncommitted files in the lane stop the merge.

When CI runs the checks, the merged commit is published as `origin/<lane>`.
It stays there if the landing fails. A rerun recognizes the commits Yoke
published and continues from the latest one when it adds only the target to
your lane; anyone else's commit there still stops the merge.

- `merge_target_moved`: the target moved during the checks or the push. The
  host took nothing, and nothing changed locally. Fetch, refresh the lane,
  re-verify and rerun; an advance made only of release pins is rebuilt
  automatically.
- `direct_push_refused`: the host refused the update. Its own message is
  shown and nothing changed locally. Rerun with `--pr`, open the request with
  `gh` or `glab`, or merge it on the host yourself. Yoke never switches to
  review on its own. Hosts other than GitHub and GitLab with protected
  branches are not supported for delivery.
- `direct_lane_differs`: the lane is back on its branch, but its head or
  status differs from the start, for example because the checks wrote files.
  Yoke lists the differences and discards nothing.
- `direct_lane_busy`: another merge is still checking this lane. Leave the
  lane alone until it ends, then rerun.

If a merge dies and leaves its lane detached, rerunning `yoke merge item`
puts the lane back before anything reads it; if the host had already accepted
the commit, the lane branch moves forward to it instead.
`yoke doctor run --only worktree-health` reports such a lane, and `--fix`
puts it back. Yoke never discards a commit or a pending merge it cannot prove
is its own: `direct_lane_unknown_commit` and `direct_lane_merge_pending` name
what it found and how to keep it.

Clone, fetch, push and the policy read all use the same sign-in, set on each
command and never written to Git config: Yoke's GitHub App where it reaches
the repository, else `gh auth git-credential` or `glab auth git-credential`
when that tool is signed in to the host, else your own Git configuration.

A queued landing can return `landing_pending=true`. Keep the lane and
resume the same command when its landing notice arrives; see
[Merge queue landings](merge-queue-landings.md). A declared queue enters a
pull request only once review approved its head commit.

## Deliver through review

Review publishes only the lane branch; Yoke never pushes your local target.
It opens the pull or merge request, or reuses the one already open for the
branch, with the sign-in the repository selects: the Yoke GitHub App, your
`gh`, or your `glab`. Yoke stores no site token and drives `gh` and `glab`
through their own API commands with your existing sign-in. The request, its
URL, source, target and the commit Yoke submitted are recorded on the item's
merge receipt.

Yoke merges only when an approval covers the submitted commit itself, the
required checks on that commit passed, and the host lets your sign-in merge.
The merge names the submitted commit, so the host refuses it if the head
moved. Yoke never turns on auto-merge. Until then the command returns
`landing_pending=true` with the item in reviewing implementation and its
lane and claims held, and names what it waits on:

- `review_waiting`: an approval of the submitted commit, a draft, required
  checks still running, or a rule the host still enforces;
- `review_changes_requested`: change the lane, commit, and rerun to submit
  the new commit;
- `review_maintainer_must_merge`: the request is ready but your sign-in may
  not merge it; rerun after a maintainer merges it;
- `review_head_pending`: the host does not show the commit just pushed as the
  request's head yet; rerun in a minute.

An approval counts only from someone who may approve on the host, and a
change request from any of them holds the merge even where the branch
requires no review. A later comment does not hide an approval.

Rerun the same command to continue. While the lane head is still the
submitted commit, the rerun resumes the request Yoke recorded without
rebuilding the lane (a request opened by hand is reused only after the
integration and tests run), so an approval is not lost; it brings the target in again only when the
host says the request is behind or conflicts. These refuse with nothing
merged: `review_head_moved` (the request's head is not the submitted commit),
`review_merge_refused` (the host would not merge it yet, in its own words),
`review_request_closed`, `review_checks_failed`, and `review_sign_in_expired`
(sign in again with `gh auth login`, `glab auth login` or
`yoke github connect`).

Close-out matches the merged request to the submitted commit and the target,
then proves the commit the host landed — a merge, squash or rebase commit —
on a fresh fetch. A rerun after close-out closes once.

GitLab ties approvals to the request rather than a commit, so Yoke counts an
approval only when it was given after GitLab recorded the submitted commit.
A merged-results pipeline counts as the submitted commit's checks.

### Review notices

While the item waits, Yoke reads the request about once a minute and tells
whoever holds the item what changed: an approval of the submitted commit,
requested changes, new comments or reviews, and a merge or close on the
host. Each notice names the command to rerun. A launched worker hears it
through its usual wake; a session you opened reads it on its next prompt.
Yoke starts no worker for a review notice, and the claim stays where it is.
With nobody holding the item, the notices wait on its `Review Watch`
section, and the next session to claim the item receives them (the claim
reports `review notices: sent N`). A notice a holder never read before it
ended goes to the next holder.

The Yoke GitHub App's requests are read by the control plane. Requests
opened with `gh` or `glab` can be read only with your sign-in, so your
machine's relay reads them while an item of yours waits in review. Right
after login the relay waits up to two minutes for the host to become
reachable before it reports `review_network_unreachable`. Three failed
reads in a row tell the holder the cause; a crash while reading counts, as
`review_reader_crashed` with its error. Ten minutes without a read tell the
holder that notices are paused. If a relay took the read but sent back no
result, the notice names its machine and says the cause is in that relay's
`relay.stderr.log`, in the state directory `yoke relay status` shows.
Otherwise it says to start the relay. `yoke relay status` does not report
failed review reads. The next good read reports whatever changed meanwhile.

A project that declares the merge queue lands lanes only through it. The
queue entry waits until an approval covers the lane head whenever the branch
requires review, even if GitHub kept an earlier approval across a push, and
a lane already approved at its head is not rebuilt before it enters.
`yoke status` and Doctor's `repository-review-access` check report whether
your tool is installed, signed in and can read the project.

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
