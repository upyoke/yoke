"""Direct delivery changes nothing local unless the host accepts the push."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from yoke_core.domain import direct_delivery as delivery


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(root: Path, name: str, text: str = "x\n") -> str:
    (root / name).write_text(text)
    git(root, "add", name)
    git(root, "commit", "-q", "-m", f"add {name}")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", "-b", "main", str(checkout)], check=True)
    for key, value in (("user.name", "Fixture"), ("user.email", "f@example.invalid")):
        git(checkout, "config", key, value)
    _commit(checkout, "base")
    git(checkout, "remote", "add", "origin", str(remote))
    git(checkout, "push", "-q", "origin", "main")
    git(checkout, "fetch", "-q", "origin")
    git(checkout, "branch", "lane")
    git(checkout, "switch", "-q", "lane")
    lane = _commit(checkout, "feature")
    git(checkout, "switch", "-q", "main")
    return checkout, remote, lane


def _state(checkout: Path, remote: Path) -> tuple[str, str, str]:
    return (
        git(checkout, "rev-parse", "main"),
        git(remote, "rev-parse", "main"),
        git(checkout, "status", "--porcelain"),
    )


def _deliver(checkout: Path, lane: str) -> delivery.Delivery:
    built = delivery.build_candidate(
        str(checkout), branch="lane", lane_sha=lane, base_ref="origin/main", target="main"
    )
    assert built.status == delivery.BUILT
    return delivery.push(str(checkout), target="main", candidate=built.sha, base=built.base)


def test_an_open_remote_takes_the_fast_forward_and_local_main_is_untouched(repo):
    checkout, remote, lane = repo
    before_main = git(checkout, "rev-parse", "main")
    sent = _deliver(checkout, lane)
    assert sent.status == delivery.DELIVERED and sent.sha == lane
    assert git(remote, "rev-parse", "main") == lane
    assert git(checkout, "rev-parse", "main") == before_main


def test_a_refusing_host_shows_its_message_and_nothing_changes(repo):
    checkout, remote, lane = repo
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'GH006: Protected branch update failed for refs/heads/main.' >&2\nexit 1\n")
    hook.chmod(0o755)
    before = _state(checkout, remote)
    sent = _deliver(checkout, lane)
    assert sent.status == delivery.REFUSED
    assert "GH006: Protected branch update failed" in sent.message
    assert _state(checkout, remote) == before


def test_a_concurrent_landing_is_a_rejection_that_leaves_local_main_alone(repo, tmp_path):
    checkout, remote, lane = repo
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    for key, value in (("user.name", "Other"), ("user.email", "o@example.invalid")):
        git(other, "config", key, value)
    _commit(other, "concurrent")
    git(other, "push", "-q", "origin", "main")
    before = _state(checkout, remote)
    git(checkout, "switch", "-q", "lane")
    git(checkout, "merge", "-q", "--no-edit", "origin/main")  # stale origin/main: no-op
    git(checkout, "switch", "-q", "main")
    sent = _deliver(checkout, git(checkout, "rev-parse", "lane"))
    assert sent.status == delivery.MOVED
    assert _state(checkout, remote) == before


def _land_during_push(checkout: Path, remote: Path, tmp_path: Path) -> str:
    """Another clone lands after the push reads the remote's old tip."""
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    for key, value in (("user.name", "Other"), ("user.email", "o@example.invalid")):
        git(other, "config", key, value)
    landed = _commit(other, "concurrent")
    hook = checkout / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(
        "#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE\n"
        f"git -C '{other}' push -q origin main\n"
    )
    hook.chmod(0o755)
    return landed


def test_a_target_that_moves_during_the_push_is_moved_not_refused(repo, tmp_path):
    """The remote advertised the old tip, so its own ref lock loses the race."""
    checkout, remote, lane = repo
    landed = _land_during_push(checkout, remote, tmp_path)
    before_main = git(checkout, "rev-parse", "main")
    sent = _deliver(checkout, lane)
    assert sent.status == delivery.MOVED, sent
    assert sent.base in sent.message and landed in sent.message
    assert git(remote, "rev-parse", "main") == landed
    assert git(checkout, "rev-parse", "main") == before_main
    assert git(checkout, "status", "--porcelain") == ""


def test_a_policy_refusal_stays_a_refusal_when_the_target_also_moved(repo, tmp_path):
    checkout, remote, lane = repo
    landed = _land_during_push(checkout, remote, tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\nread old new ref\n"
        f'[ "$new" = "{lane}" ] || exit 0\n'
        "echo 'main is protected' >&2\nexit 1\n"
    )
    hook.chmod(0o755)
    sent = _deliver(checkout, lane)
    assert sent.status == delivery.REFUSED
    assert "main is protected" in sent.message
    assert git(remote, "rev-parse", "main") == landed


def test_a_ref_lock_failure_on_an_unmoved_target_is_a_refusal(repo):
    checkout, remote, lane = repo
    (remote / "refs" / "heads" / "main.lock").write_text("")
    before = _state(checkout, remote)
    sent = _deliver(checkout, lane)
    assert sent.status == delivery.REFUSED, sent
    assert "main.lock" in sent.message
    assert _state(checkout, remote) == before


def test_a_diverged_target_gets_a_merge_commit_built_without_checkout(repo, tmp_path):
    checkout, remote, lane = repo
    git(checkout, "switch", "-q", "-c", "side", "main")
    side = _commit(checkout, "side")
    git(checkout, "push", "-q", "origin", "side:main")
    git(checkout, "fetch", "-q", "origin")
    git(checkout, "switch", "-q", "main")
    head_before = git(checkout, "rev-parse", "HEAD")
    built = delivery.build_candidate(
        str(checkout), branch="lane", lane_sha=lane, base_ref="origin/main", target="main"
    )
    assert built.status == delivery.BUILT and built.base == side
    parents = git(checkout, "rev-list", "--parents", "-n1", built.sha).split()[1:]
    assert parents == [side, lane]
    assert git(checkout, "log", "-1", "--format=%s", built.sha) == "Merge branch 'lane'"
    assert git(checkout, "rev-parse", "HEAD") == head_before


def test_a_conflicting_lane_names_its_paths_and_builds_nothing(repo):
    checkout, remote, lane = repo
    git(checkout, "switch", "-q", "-c", "side", "main")
    _commit(checkout, "feature", "other\n")
    git(checkout, "push", "-q", "origin", "side:main")
    git(checkout, "fetch", "-q", "origin")
    built = delivery.build_candidate(
        str(checkout), branch="lane", lane_sha=lane, base_ref="origin/main", target="main"
    )
    assert built.status == delivery.CONFLICT and "feature" in built.message


def test_no_remote_fast_forwards_the_checked_out_target(repo):
    checkout, remote, lane = repo
    git(checkout, "remote", "remove", "origin")
    base = git(checkout, "rev-parse", "main")
    built = delivery.build_candidate(
        str(checkout), branch="lane", lane_sha=lane, base_ref="main", target="main"
    )
    applied = delivery.apply_locally(str(checkout), target="main", candidate=built.sha, base=base)
    assert applied.status == delivery.DELIVERED
    assert git(checkout, "rev-parse", "main") == lane
    assert git(checkout, "status", "--porcelain") == ""


def test_the_boundary_quotes_the_whole_refusal_block():
    output = (
        "Pushing abc...\ndirect_push_refused: origin refused the push to main:\n"
        "GH013: Repository rule violations found\nNothing changed locally. Send it to review\n"
        "YOKE_REPO_ROOT=/x\n"
    )
    refusal = delivery.delivery_refusal(output)
    assert refusal.startswith("direct_push_refused:") and "GH013" in refusal
    assert "YOKE_REPO_ROOT" not in refusal
    assert delivery.engine_line("a\nYOKE_DELIVERY_BASE=1\nYOKE_DELIVERY_BASE=2", "YOKE_DELIVERY_BASE=") == "YOKE_DELIVERY_BASE=2"
