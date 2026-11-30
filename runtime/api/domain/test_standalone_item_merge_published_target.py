"""Published ancestry survives a rejected push and a refreshed-lane retry."""

import subprocess

import pytest

from yoke_core.domain import standalone_item_merge as boundary
from yoke_core.domain import standalone_item_merge_git as reads
from yoke_core.domain import standalone_item_merge_post_push as publication
from runtime.api.domain.standalone_merge_simulation_support import (
    git,
    integrate_candidate,
    make_checkout,
    merge,
    stub_receipts,
)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "yoke_core.domain.standalone_post_push_policy.project_ci_workflow_file",
        lambda _p: "ci.yml",
    )
    repo = make_checkout(tmp_path)
    remote = tmp_path / "origin.git"
    git(repo, "init", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "origin", "main")
    monkeypatch.setattr(
        reads,
        "_git",
        lambda root, *args: subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True
        ),
    )
    stub_receipts(monkeypatch)
    monkeypatch.setattr(boundary, "stamp_merged_at", lambda *_a, **_k: None)
    monkeypatch.setattr(publication, "github_merge_enabled", lambda *_a: True)
    monkeypatch.setattr(
        publication,
        "await_post_push_checks",
        lambda *_a: publication.PostPushVerdict("no_checks"),
    )
    monkeypatch.setattr(publication, "fast_forward_main_checkout", lambda *_a: "")
    return repo, remote


def test_unpublished_local_merge_is_not_a_landing(checkout):
    repo, _ = checkout
    candidate = git(repo, "rev-parse", "ITEM-1")
    git(repo, "merge", "--no-edit", "ITEM-1")

    assert reads.containing_ref(str(repo), candidate, "main") == ""
    assert not reads.is_landed(str(repo), candidate, "main")
    assert reads.changed_files(
        str(repo), candidate, reads.current_base_ref(str(repo), "main")
    ) == ("feature.txt",)

    git(repo, "push", "origin", "main")
    assert reads.containing_ref(str(repo), candidate, "main") == "origin/main"


def _clone_other(repo, remote):
    other = repo.parent / "other"
    git(repo, "clone", "--branch", "main", str(remote), str(other))
    git(other, "config", "user.email", "test@test.com")
    git(other, "config", "user.name", "Test")
    return other


def _advance(other, name, content, subject):
    (other / name).write_text(content)
    git(other, "add", name)
    git(other, "commit", "-m", subject)
    git(other, "push", "origin", "main")


def _branches(repo):
    return git(repo, "branch", "--format=%(refname:short)").splitlines()


def test_target_advance_refuses_then_refreshed_lane_lands(checkout, monkeypatch):
    repo, remote = checkout
    other = _clone_other(repo, remote)
    local_main = git(repo, "rev-parse", "main")
    attempts = []

    def engine(**kwargs):
        attempts.append(kwargs["source_sha"])
        advance = (
            (lambda: _advance(other, "other.txt", "advanced\n", "Advance target during CI"))
            if len(attempts) == 1
            else None
        )
        return integrate_candidate(after_fetch=advance, **kwargs)

    monkeypatch.setattr(boundary, "_run_merge_engine", engine)
    first = merge(repo)

    assert not first.ok
    assert first.error.startswith("merge_target_moved:")
    assert "Refresh the lane, re-verify, then rerun `yoke merge item" in first.error
    assert "[rejected]" in first.error
    assert not first.merge_sha
    assert first.touched_files == ("feature.txt",)
    # Nothing changed locally or on the host but the other landing.
    assert git(repo, "rev-parse", "main") == local_main
    assert not reads.is_ancestor(str(repo), first.commit_sha, "origin/main")
    assert git(other, "rev-parse", "HEAD") == git(repo, "rev-parse", "origin/main")

    git(repo, "checkout", "ITEM-1")
    git(repo, "rebase", "origin/main")
    git(repo, "checkout", "main")
    second = merge(repo)

    assert second.ok, second.error
    assert not second.already_merged
    assert len(attempts) == 2
    assert second.touched_files == ("feature.txt",)
    assert reads.is_ancestor(str(repo), second.commit_sha, "origin/main")
    # Local main moved only after the host accepted the landing.
    assert git(repo, "rev-parse", "main") == git(repo, "rev-parse", "origin/main")
    assert not any("-unpublished-" in name for name in _branches(repo))


def test_a_lane_the_engine_integrated_records_the_commit_it_pushed(
    checkout, monkeypatch
):
    """Main fast-forwards to a lane merge whose first parent is the old lane head."""
    repo, remote = checkout
    candidate = git(repo, "rev-parse", "ITEM-1")
    _advance(_clone_other(repo, remote), "other.txt", "advanced\n", "Advance target")
    records, checked = [], []
    monkeypatch.setattr(
        publication.receipts, "record", lambda _id, receipt: records.append(receipt) or ""
    )
    monkeypatch.setattr(
        publication,
        "observe_post_push_checks",
        lambda _project, sha, *_a: (
            checked.append(sha) or publication.PostPushVerdict("no_checks"),
            False,
        ),
    )

    def engine(**kwargs):
        git(repo, "fetch", "origin", "main")
        git(repo, "checkout", "ITEM-1")
        git(repo, "merge", "--no-edit", "origin/main")
        git(repo, "checkout", "main")
        return integrate_candidate(**kwargs)

    monkeypatch.setattr(boundary, "_run_merge_engine", engine)
    outcome = merge(repo)

    landed = git(remote, "rev-parse", "main")
    assert outcome.ok, outcome.error
    assert git(repo, "rev-parse", f"{landed}^1") == candidate
    assert outcome.commit_sha == candidate and outcome.merge_sha == landed
    assert records[-1].merge_sha == landed and checked == [landed]


def test_unpublished_local_merge_does_not_skip_the_engine(checkout, monkeypatch):
    repo, _ = checkout
    git(repo, "merge", "--no-edit", "ITEM-1")
    calls = []

    def engine(**kwargs):
        calls.append(kwargs)
        return 1, "refresh the lane and re-verify"

    monkeypatch.setattr(boundary, "_run_merge_engine", engine)
    outcome = merge(repo)

    assert not outcome.ok
    assert not outcome.already_merged
    assert len(calls) == 1
    assert outcome.touched_files == ("feature.txt",)


def test_permission_failure_keeps_its_original_diagnostic(checkout, monkeypatch):
    repo, _ = checkout
    local_main = git(repo, "rev-parse", "main")
    plain = reads._git
    denial = (
        "remote: Permission to example/local.git denied to bot.\n"
        "fatal: unable to access 'https://example/local.git/': "
        "The requested URL returned error: 403"
    )

    def denied(root, *args):
        if args[:1] == ("push",):
            return subprocess.CompletedProcess(args, 128, "", denial)
        return plain(root, *args)

    monkeypatch.setattr(reads, "_git", denied)
    monkeypatch.setattr(boundary, "_run_merge_engine", integrate_candidate)
    outcome = merge(repo)

    assert not outcome.ok and not outcome.merge_sha and not outcome.pushed
    assert "Permission to example/local.git denied" in outcome.error
    assert "merge_target_moved" not in outcome.error
    assert git(repo, "rev-parse", "main") == local_main


@pytest.mark.parametrize("pin_advances", [1, 3])
def test_pin_only_target_advance_self_recovers(checkout, monkeypatch, pin_advances):
    repo, remote = checkout
    other = _clone_other(repo, remote)
    local_main = git(repo, "rev-parse", "main")
    attempts = []

    def engine(**kwargs):
        attempts.append(kwargs["source_sha"])
        # The real engine integrates origin into the lane before its checks.
        git(repo, "fetch", "origin", "main")
        git(repo, "checkout", "ITEM-1")
        git(repo, "merge", "--no-edit", "origin/main")
        git(repo, "checkout", "main")
        number = len(attempts)
        pin = (
            (lambda: _advance(other, "pin.txt", f"0.1.{number}\n", f"Pin prod Yoke 0.1.{number}"))
            if number <= pin_advances
            else None
        )
        return integrate_candidate(after_fetch=pin, **kwargs)

    monkeypatch.setattr(boundary, "_run_merge_engine", engine)
    outcome = merge(repo)
    assert outcome.ok is (pin_advances == 1)
    assert len(attempts) == min(pin_advances + 1, 3)
    landed = reads.is_ancestor(str(repo), git(repo, "rev-parse", "ITEM-1"), "origin/main")
    assert landed is (pin_advances == 1)
    if pin_advances == 3:
        assert outcome.error.startswith("merge_target_moved:")
        assert git(repo, "rev-parse", "main") == local_main
    else:
        assert git(repo, "rev-parse", "main") == git(repo, "rev-parse", "origin/main")
    # The rebuild resets nothing and retains no side branch.
    assert sorted(_branches(repo)) == ["ITEM-1", "main"]
    assert any(
        "advanced only by release pins" in warning and "Pin prod Yoke 0.1.1" in warning
        for warning in outcome.warnings
    )
