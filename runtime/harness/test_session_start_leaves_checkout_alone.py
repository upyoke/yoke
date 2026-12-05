"""Session start and resume leave a checkout's Git state and files alone.

Real Git in throwaway repositories whose remote has moved on. Both homes of
the SessionStart duties run for each harness: the relay client's, and the
in-process dispatch's with only its control-plane work replaced.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest
from yoke_contracts.hook_runner.project_scope import HookProjectScope

from yoke_core.hooks import session_dispatch
from yoke_core.hooks.types import HookContext
from yoke_harness.hooks import session_lifecycle as lifecycle

_SID = "11111111-2222-3333-4444-555555555555"
_IN_PROCESS_START = {
    "claude": "yoke_core.hooks.session_dispatch._run_claude_session_start",
    "codex": "yoke_core.hooks.session_dispatch._run_codex_session_start",
    "cursor": "yoke_core.hooks.session_dispatch_cursor.run_session_start",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        # Reading status must not rewrite the index this test compares.
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    ).stdout


def _identify(repo: Path) -> None:
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture(params=["clean default branch", "feature branch with changes"])
def behind(request, tmp_path: Path) -> Path:
    """A checkout whose default branch is behind its remote."""
    origin, seed = tmp_path / "origin.git", tmp_path / "seed"
    _git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(origin))
    _git(tmp_path, "init", "-q", "--initial-branch=main", str(seed))
    _identify(seed)
    _commit(seed, "base.txt")
    _git(seed, "remote", "add", "origin", str(origin))
    _git(seed, "push", "-q", "origin", "main")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", "-q", str(origin), str(checkout))
    _identify(checkout)
    _git(checkout, "fetch", "-q", "origin")
    _commit(seed, "newer.txt")
    _git(seed, "push", "-q", "origin", "main")
    if request.param.startswith("feature"):
        _git(checkout, "checkout", "-q", "-b", "feature")
        (checkout / "staged.txt").write_text("staged\n", encoding="utf-8")
        _git(checkout, "add", "staged.txt")
        (checkout / "base.txt").write_text("edited\n", encoding="utf-8")
        (checkout / "untracked.txt").write_text("untracked\n", encoding="utf-8")
    return checkout


def _state(checkout: Path) -> dict[str, object]:
    git_dir = checkout / ".git"
    return {
        "refs": _git(checkout, "for-each-ref"),
        "HEAD": (git_dir / "HEAD").read_bytes(),
        "FETCH_HEAD": (git_dir / "FETCH_HEAD").read_bytes(),
        "index": (git_dir / "index").read_bytes(),
        "status": _git(checkout, "status", "--porcelain"),
        "reflogs": {
            path.relative_to(git_dir).as_posix(): path.read_bytes()
            for path in sorted((git_dir / "logs").rglob("*"))
            if path.is_file()
        },
        "files": {
            path.name: path.read_bytes()
            for path in sorted(checkout.iterdir())
            if path.is_file()
        },
    }


@pytest.mark.parametrize("source", ["startup", "resume"])
@pytest.mark.parametrize("family", ["claude", "codex", "cursor"])
def test_client_session_start_changes_nothing(
    behind: Path, tmp_path: Path, monkeypatch, family: str, source: str
) -> None:
    monkeypatch.setenv("CLAUDE_ENV_FILE", str(tmp_path / "claude.env"))
    payload = {"session_id": _SID, "cwd": str(behind), "source": source}
    executor = "claude-code" if family == "claude" else family
    before = _state(behind)

    with mock.patch.object(
        lifecycle,
        "resolve_hook_project_scope",
        return_value=HookProjectScope(project_id=7),
    ):
        lifecycle.session_lifecycle("SessionStart", payload, executor)

    assert _state(behind) == before
    # The duty that stays still ran, so this was a project session start.
    assert (tmp_path / "claude.env").exists() is (family == "claude")


@pytest.mark.parametrize("source", ["startup", "resume"])
@pytest.mark.parametrize("family", ["claude", "codex", "cursor"])
def test_in_process_session_start_changes_nothing(
    behind: Path, family: str, source: str
) -> None:
    context = HookContext(
        event_name="SessionStart",
        executor_family=family,
        executor_surface=family,
        session_id=_SID,
        payload={"session_id": _SID, "cwd": str(behind), "source": source},
    )
    before = _state(behind)

    with (
        mock.patch.object(
            session_dispatch, "_root_and_db", return_value=(str(behind), "db")
        ),
        mock.patch.object(session_dispatch, "_is_yoke_target", return_value=True),
        mock.patch(_IN_PROCESS_START[family], return_value="") as start,
        mock.patch.object(session_dispatch, "_reap_stale_sessions") as reap,
    ):
        session_dispatch.evaluate(context)

    start.assert_called_once()
    reap.assert_called_once()
    assert _state(behind) == before


def test_client_session_start_in_a_lane_changes_nothing(
    behind: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("CLAUDE_ENV_FILE", str(tmp_path / "claude.env"))
    lane = tmp_path / "lane"
    _git(behind, "worktree", "add", "-q", "-b", "lane", str(lane))
    before = _state(behind)

    with mock.patch.object(
        lifecycle,
        "resolve_hook_project_scope",
        return_value=HookProjectScope(project_id=7),
    ):
        lifecycle.session_lifecycle(
            "SessionStart", {"session_id": _SID, "cwd": str(lane)}, "claude-code"
        )

    assert _state(behind) == before
    assert (tmp_path / "claude.env").exists()
