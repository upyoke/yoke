"""A direct push moves the lane only after the host accepts the checked commit."""

from __future__ import annotations

import subprocess

import pytest

from runtime.api.domain.standalone_merge_simulation_support import git
from runtime.api.engines.direct_lane_test_support import RULE, make_landing
from yoke_core.domain import direct_lane_merge as lane_merge
from yoke_core.domain import qa_case_ci_lane
from yoke_core.engines import merge_worktree as engine
from yoke_core.engines import merge_worktree_direct_lane as direct_lane


@pytest.fixture
def landing(monkeypatch, tmp_path):
    return make_landing(monkeypatch, tmp_path)


def test_a_push_refused_after_main_moved_changes_nothing_locally(landing, tmp_path):
    moved = landing.advance()
    seen = tmp_path / "seen"
    landing.hook(
        f"git --git-dir='{landing.repo.as_posix()}/.git' rev-parse refs/heads/finished > '{seen.as_posix()}'\n"
        f"echo \"$new\" >> '{seen.as_posix()}'\necho '{RULE}' >&2\nexit 1"
    )
    before = landing.state()
    outcome = landing.merge()

    assert outcome.error.startswith("direct_push_refused:"), outcome
    assert RULE in outcome.error and "Nothing changed locally" in outcome.error
    assert landing.state() == before
    lane_during_push, pushed = seen.read_text().split()
    assert lane_during_push == before["lane head"]
    assert [pushed] == landing.checked
    git(landing.repo, "merge-base", "--is-ancestor", moved, pushed)
    assert git(landing.remote, "rev-parse", "main") == moved
    assert pushed not in landing.recorded


def test_an_accepted_push_lands_the_checked_commit_then_moves_the_lane(landing):
    moved = landing.advance()
    before = landing.state()
    outcome = landing.merge()

    assert outcome.ok, outcome.error
    [checked] = landing.checked
    assert outcome.merge_sha == checked == git(landing.remote, "rev-parse", "main")
    assert git(landing.repo, "rev-parse", f"{checked}^1") == before["lane head"]
    git(landing.repo, "merge-base", "--is-ancestor", moved, checked)
    after = landing.state()
    assert after == {**before, "lane head": checked, "main": checked}
    # Saved once, on the lane branch, after the host accepted it.
    assert landing.recorded == [checked]


def test_failed_checks_return_the_lane(landing, monkeypatch):
    landing.advance()
    monkeypatch.setattr(engine, "run_tests", lambda _ctx: (1, "tests failed"))
    before = landing.state()
    outcome = landing.merge()
    assert not outcome.ok and "Nothing changed locally" in outcome.output
    assert landing.state() == before and not landing.recorded


def test_a_raise_during_checks_returns_the_lane(landing, monkeypatch):
    landing.advance()

    def explode(_ctx):
        raise RuntimeError("checks exploded")

    monkeypatch.setattr(engine, "run_tests", explode)
    before = landing.state()
    outcome = landing.merge()
    assert "checks exploded" in outcome.error
    assert landing.state() == before and lane_merge.load(str(landing.lane)) is None


@pytest.mark.parametrize("fetched", [False, True])
def test_a_target_that_moves_during_the_checks_is_never_merged_unchecked(
    landing, monkeypatch, fetched
):
    """Whether or not another session already fetched the new target here."""
    landing.advance("before.txt")

    def check(_ctx):
        landing.checked.append(landing.advance("during.txt"))
        if fetched:
            git(landing.repo, "fetch", "-q", "origin")

    monkeypatch.setattr(engine, "run_tests", check)
    before = landing.state()
    outcome = landing.merge()
    assert outcome.error.startswith("merge_target_moved:"), outcome
    assert "Nothing changed locally" in outcome.error
    assert landing.state() == before
    assert git(landing.remote, "rev-parse", "main") == landing.checked[-1]


def test_a_target_that_moves_during_the_push_changes_no_ref_at_all(landing):
    """The release-pin check reads the new target without moving origin/main."""
    hook = landing.repo / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    (landing.other / "race.txt").write_text("x\n")
    git(landing.other, "add", "race.txt")
    git(landing.other, "commit", "-q", "-m", "race")
    hook.write_text(
        "#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE\n"
        f"git -C '{landing.other.as_posix()}' push -q origin HEAD:main\n",
        newline="\n",
    )
    hook.chmod(0o755)

    def refs():
        return (
            git(landing.repo, "for-each-ref"),
            git(landing.repo, "status", "--porcelain", "--branch"),
        )

    before, refs_before = landing.state(), refs()
    outcome = landing.merge()
    assert outcome.error.startswith("merge_target_moved:"), outcome
    assert landing.state() == before and refs() == refs_before
    assert git(landing.remote, "log", "-1", "--format=%s", "main") == "race"


def test_a_conflict_returns_the_lane(landing):
    landing.advance("feature.txt", "theirs\n")
    before = landing.state()
    outcome = landing.merge()
    assert outcome.exit_code == 3 and "Nothing changed locally" in outcome.output
    assert landing.state() == before


def test_a_commit_hook_refusal_returns_the_lane(landing):
    landing.advance()
    hook = landing.repo / ".git" / "hooks" / "pre-merge-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(
        "#!/bin/sh\necho 'authored-file-limit' >&2\nexit 1\n", newline="\n"
    )
    hook.chmod(0o755)
    before = landing.state()
    outcome = landing.merge()
    assert not outcome.ok and "Nothing changed locally" in outcome.output
    assert landing.state() == before and not landing.checked


def test_a_commit_made_during_the_checks_is_not_pushed_or_discarded(
    landing, monkeypatch
):
    landing.advance()

    def check(_ctx):
        (landing.lane / "mine.txt").write_text("mine\n")
        git(landing.lane, "add", "mine.txt")
        git(landing.lane, "commit", "-q", "-m", "mine")
        landing.checked.append(git(landing.lane, "rev-parse", "HEAD"))

    monkeypatch.setattr(engine, "run_tests", check)
    remote_main = git(landing.remote, "rev-parse", "main")
    outcome = landing.merge()
    assert outcome.error.startswith("direct_lane_unknown_commit:"), outcome
    assert "direct_lane_candidate_changed" in outcome.output
    assert landing.checked[-1] in outcome.error
    assert git(landing.lane, "rev-parse", "HEAD") == landing.checked[-1]
    assert git(landing.remote, "rev-parse", "main") == remote_main


def test_files_the_checks_leave_are_reported_not_discarded(landing, monkeypatch):
    landing.refuse()
    monkeypatch.setattr(
        engine, "run_tests", lambda _c: (landing.lane / "out.txt").write_text("x") and None
    )
    outcome = landing.merge()
    assert outcome.error.startswith("direct_push_refused:") and RULE in outcome.error
    assert "Nothing changed locally" not in outcome.error
    assert "direct_lane_differs" in outcome.error and "out.txt" in outcome.error
    assert git(landing.lane, "branch", "--show-current") == "finished"
    assert (landing.lane / "out.txt").is_file()


def test_a_branch_without_its_own_folder_never_builds_in_the_main_checkout(landing):
    git(landing.repo, "worktree", "remove", str(landing.lane))
    landing.ctx.worktree_path = str(landing.repo)
    before = git(landing.repo, "rev-parse", "HEAD"), git(landing.repo, "status", "--porcelain")
    outcome = landing.merge()
    assert outcome.error.startswith("direct_lane_missing:"), outcome
    assert before == (
        git(landing.repo, "rev-parse", "HEAD"), git(landing.repo, "status", "--porcelain")
    )
    assert git(landing.repo, "branch", "--show-current") == "main"


def test_managed_files_are_not_committed_before_the_host_accepts(landing):
    managed = "ouroboros/simulation-1.md"
    for root in (landing.repo, landing.lane):
        (root / "ouroboros").mkdir()
        (root / managed).write_text("note\n")
    before = landing.state()
    outcome = landing.merge()
    assert not outcome.ok and outcome.exit_code == 4
    assert landing.state() == before

    (landing.lane / managed).unlink()
    landing.refuse()
    before = landing.state()
    assert landing.merge().error.startswith("direct_push_refused:")
    assert landing.state() == before and managed.split("/")[0] in before["main status"]


def _publish_during_checks(landing, monkeypatch):
    """What CI does: publish the candidate as the remote lane branch."""

    def check(ctx):
        head = git(landing.lane, "rev-parse", "HEAD")
        landing.checked.append(head)
        assert direct_lane.publish_ref(ctx, head) == head
        qa_case_ci_lane.push_lane(
            landing.lane, "finished", project="", target="main", source_ref=head
        )

    monkeypatch.setattr(engine, "run_tests", check)


def test_a_retry_continues_the_candidate_its_checks_published(landing, monkeypatch):
    landing.advance()
    landing.refuse()
    _publish_during_checks(landing, monkeypatch)
    before = landing.state()
    for _attempt in range(2):
        assert landing.merge().error.startswith("direct_push_refused:")
        assert landing.state() == before and not landing.recorded
    assert len(set(landing.checked)) == 1

    (landing.remote / "hooks" / "pre-receive").unlink()
    moved = landing.advance("later.txt")
    outcome = landing.merge()
    assert outcome.ok, outcome.error
    landed = git(landing.remote, "rev-parse", "main")
    assert landed == landing.checked[-1] == git(landing.lane, "rev-parse", "finished")
    for part in (moved, landing.checked[0]):
        git(landing.repo, "merge-base", "--is-ancestor", part, landed)
    assert git(landing.remote, "rev-parse", "finished") == landed


def test_lane_work_after_a_refusal_replaces_the_published_candidate(
    landing, monkeypatch
):
    landing.advance()
    landing.refuse()
    _publish_during_checks(landing, monkeypatch)
    assert landing.merge().error.startswith("direct_push_refused:")
    (landing.lane / "fix.txt").write_text("fix\n")
    git(landing.lane, "add", "fix.txt")
    git(landing.lane, "commit", "-q", "-m", "fix")
    (landing.remote / "hooks" / "pre-receive").unlink()
    outcome = landing.merge()
    assert outcome.ok, outcome.error
    assert landing.checked[0] != landing.checked[1] == outcome.merge_sha
    assert git(landing.repo, "show", "main:fix.txt") == "fix"


def test_someone_elses_remote_lane_commit_still_blocks(landing):
    git(landing.other, "fetch", "-q", str(landing.repo), "finished")
    git(landing.other, "checkout", "-q", "FETCH_HEAD")
    (landing.other / "theirs.txt").write_text("x\n")
    git(landing.other, "add", "theirs.txt")
    git(landing.other, "commit", "-q", "-m", "theirs")
    git(landing.other, "push", "-q", "origin", "HEAD:refs/heads/finished")
    git(landing.repo, "fetch", "-q", "origin")
    before = landing.state()
    assert not landing.merge().ok
    assert landing.state() == before and not landing.checked


def test_the_npm_lockfile_rewrite_stays_out_of_the_lane(landing, monkeypatch):
    for name in ("package.json", "package-lock.json"):
        (landing.lane / name).write_text("{}\n")
    git(landing.lane, "add", ".")
    git(landing.lane, "commit", "-q", "-m", "node project")
    landing.advance()
    landing.refuse()
    real = subprocess.run

    def run(argv, *args, **kwargs):
        if list(argv[:2]) == ["npm", "install"]:
            (landing.lane / "package-lock.json").write_text('{"rewritten": true}\n')
            return subprocess.CompletedProcess(argv, 0)
        return real(argv, *args, **kwargs)

    monkeypatch.setattr("yoke_core.engines.merge_worktree_rebase.subprocess.run", run)
    before = landing.state()
    assert "Nothing changed locally" in landing.merge().error
    assert landing.state() == before
