"""Setup chooses an existing checkout's default branch from its local refs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.api.cli.yoke_operations_cli_project_clone_outcome_test_support import (
    _git,
)
from yoke_cli.config import github_publish, onboard_local_checkout_identity
from yoke_cli.config import project_clone_support as clone
from yoke_cli.config import project_publish_support as publish
from yoke_core.domain import direct_delivery


def _repo(root: Path, *branches: str, current: str) -> Path:
    root.mkdir()
    _git(root, "init", "--initial-branch", current)
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "kept.txt").write_text("kept\n")
    _git(root, "add", "kept.txt")
    _git(root, "commit", "-m", "seed")
    for branch in branches:
        _git(root, "branch", branch)
    return root


def _set_origin_head(root: Path, branch: str) -> None:
    ref = f"refs/remotes/origin/{branch}"
    _git(root, "update-ref", ref, "HEAD")
    _git(root, "symbolic-ref", "refs/remotes/origin/HEAD", ref)


def _add_origin(root: Path) -> None:
    _git(root, "remote", "add", "origin", "/nowhere/repos/origin.git")


@pytest.fixture
def chosen(monkeypatch):
    monkeypatch.setattr(
        onboard_local_checkout_identity.github_state,
        "clone_web_url",
        lambda _result: "https://github.com",
    )

    def choose(root: Path) -> str:
        result = SimpleNamespace()
        onboard_local_checkout_identity.inspect(result, str(root))
        return result.project_source_default_branch

    return choose


@pytest.mark.parametrize("origin", [False, True])
@pytest.mark.parametrize(
    ("branches", "current", "expected"),
    [
        (["main"], "feature", "main"),
        (["master"], "feature", "master"),
        ([], "feature", "feature"),
        (["main", "master"], "feature", "main"),
        (["main"], "master", "master"),
        (["master"], "main", "main"),
    ],
)
def test_without_origin_head(tmp_path, chosen, branches, current, expected, origin):
    root = _repo(tmp_path / "repo", *branches, current=current)
    if origin:
        _add_origin(root)

    assert chosen(root) == expected


def test_origin_head_wins(tmp_path, chosen):
    root = _repo(tmp_path / "repo", "main", "master", current="feature")
    _add_origin(root)
    _set_origin_head(root, "release/trunk")

    assert chosen(root) == "release/trunk"


def test_a_dangling_origin_head_is_ignored(tmp_path, chosen):
    root = _repo(tmp_path / "repo", "main", current="feature")
    _add_origin(root)
    _set_origin_head(root, "gone")
    _git(root, "update-ref", "-d", "refs/remotes/origin/gone")

    assert chosen(root) == "main"


def test_a_detached_head_is_refused(tmp_path, chosen):
    root = _repo(tmp_path / "repo", current="main")
    _add_origin(root)
    _set_origin_head(root, "main")
    _git(root, "checkout", "--detach")

    with pytest.raises(RuntimeError, match="current git branch"):
        chosen(root)


def test_an_empty_repository_without_origin_keeps_its_branch(tmp_path, chosen):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "--initial-branch", "trunk")

    assert chosen(root) == "trunk"


def test_an_unborn_branch_with_origin_uses_the_normal_order(tmp_path, chosen):
    root = _repo(tmp_path / "repo", current="main")
    _add_origin(root)
    _git(root, "checkout", "--orphan", "pages")

    assert chosen(root) == "main"


@pytest.mark.parametrize("stale_origin_head", [False, True])
def test_publishing_an_orphan_branch_never_moves_main(
    tmp_path, chosen, monkeypatch, stale_origin_head
):
    root = _repo(tmp_path / "repo", current="main")
    if stale_origin_head:
        _set_origin_head(root, "main")
    main = _git(root, "rev-parse", "main")
    _git(root, "checkout", "--orphan", "pages")
    _git(root, "rm", "-rf", ".")
    (root / "page.txt").write_text("page\n")
    monkeypatch.setattr(
        github_publish, "create_repo", lambda *_a, **_k: {"full_name": "o/r"}
    )
    pushed: list[str] = []
    monkeypatch.setattr(
        publish,
        "publish_to_remote",
        lambda _root, **kwargs: pushed.append(kwargs["default_branch"]),
    )
    request = publish.PublishRequest(
        owner="o", name="r", user_login="o", token="FAKETOKEN"
    )

    publish.create_and_publish(root, request, default_branch=chosen(root))

    assert _git(root, "rev-parse", "main") == main
    assert _git(root, "show", "main:kept.txt") == "kept"
    assert pushed == ["pages"]


def test_fork_lanes_and_delivery_never_push_to_the_source(tmp_path, monkeypatch):
    root = _repo(tmp_path / "repo", "feature", current="main")
    source, fork = tmp_path / "source.git", tmp_path / "fork.git"
    for bare in (source, fork):
        _git(tmp_path, "clone", "--bare", str(root), str(bare))
    _git(root, "remote", "add", "origin", str(source))
    _git(root, "fetch", "origin")
    _git(root, "branch", "--set-upstream-to", "origin/main", "main")
    _git(root, "switch", "feature")
    before = _git(source, "for-each-ref")
    monkeypatch.setattr(clone, "run_git", lambda cwd, *args, **_k: _git(cwd, *args))

    clone.set_fork_remotes(root, fork_url=str(fork))
    assert _git(root, "config", "branch.main.remote") == "upstream"
    base = _git(root, "rev-parse", "main")
    lane = tmp_path / "lane"
    _git(root, "worktree", "add", "-b", "lane", str(lane), "main")
    _git(lane, "commit", "--allow-empty", "-m", "lane work")
    candidate = _git(lane, "rev-parse", "HEAD")
    _git(lane, "push", "-u", "origin", "lane")
    delivered = direct_delivery.push(
        str(root), target="main", candidate=candidate, base=base
    )

    assert delivered.status == direct_delivery.DELIVERED
    assert _git(fork, "rev-parse", "main") == candidate
    assert _git(fork, "rev-parse", "lane") == candidate
    assert _git(source, "for-each-ref") == before
