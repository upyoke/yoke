"""Write-target facts reuse repository answers only while Git state is unchanged."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from yoke_contracts.hook_runner.bash_paths import canonical_native_path
from yoke_harness.hooks import client_write_targets as targets


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
         "--allow-empty", "-m", "init", cwd=repo)
    return repo


def test_a_new_or_removed_lane_is_seen_on_the_next_hook(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lane = tmp_path / "lane"
    assert canonical_native_path(str(lane)) not in targets._worktrees(str(repo))

    _git("worktree", "add", "-q", str(lane), cwd=repo)
    assert canonical_native_path(str(lane)) in targets._worktrees(str(repo))

    _git("worktree", "remove", str(lane), cwd=repo)
    assert canonical_native_path(str(lane)) not in targets._worktrees(str(repo))


def test_unchanged_repository_answers_spawn_no_git(tmp_path: Path, monkeypatch) -> None:
    repo = _repo(tmp_path)
    _git("worktree", "add", "-q", str(tmp_path / "lane"), cwd=repo)
    calls = []
    real = targets._git

    def counted(*args, **kwargs):
        calls.append(args[1][0])
        return real(*args, **kwargs)

    monkeypatch.setattr(targets, "_git", counted)
    first = targets._worktrees(str(repo))
    targets._ignored(str(repo), [os.path.join(str(repo), "a.txt")])
    spawned = list(calls)
    calls.clear()

    assert targets._worktrees(str(repo)) == first
    targets._ignored(str(repo), [os.path.join(str(repo), "a.txt")])
    assert "worktree" in spawned and "rev-parse" in spawned
    assert "check-ignore" in spawned
    assert calls == []


def test_routine_git_writes_inside_a_lane_keep_the_listing(tmp_path: Path, monkeypatch) -> None:
    """Index and lock writes touch the entry folder, not the lane set."""
    repo = _repo(tmp_path)
    lane = tmp_path / "lane"
    _git("worktree", "add", "-q", str(lane), cwd=repo)
    targets._worktrees(str(repo))
    entry = next((repo / ".git" / "worktrees").iterdir())
    (entry / "index.lock").write_text("")
    (entry / "index.lock").unlink()
    os.utime(entry, (1, 1))
    calls = []
    real = targets._git
    monkeypatch.setattr(
        targets, "_git", lambda *a, **k: calls.append(a[1][0]) or real(*a, **k)
    )

    assert canonical_native_path(str(lane)) in targets._worktrees(str(repo))
    assert calls == []


def test_a_moved_lane_is_seen_on_the_next_hook(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lane, moved = tmp_path / "lane", tmp_path / "moved"
    _git("worktree", "add", "-q", str(lane), cwd=repo)
    assert canonical_native_path(str(lane)) in targets._worktrees(str(repo))

    _git("worktree", "move", str(lane), str(moved), cwd=repo)
    listed = targets._worktrees(str(repo))
    assert canonical_native_path(str(moved)) in listed
    assert canonical_native_path(str(lane)) not in listed


def _ignored_now(repo: Path, relative: str, monkeypatch) -> tuple[bool | None, list[str]]:
    calls: list[str] = []
    real = targets._git
    path = canonical_native_path(os.path.join(str(repo), relative))
    with monkeypatch.context() as scoped:
        scoped.setattr(
            targets, "_git", lambda *a, **k: calls.append(a[1][0]) or real(*a, **k)
        )
        answer = targets._ignored(canonical_native_path(str(repo)), [path])[path]
    return answer, calls


def test_ignore_answers_follow_every_rule_file_and_the_index(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path)
    (repo / "pkg").mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is False
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (False, [])

    (repo / ".gitignore").write_text("*.log\n")
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (True, ["check-ignore"])
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (True, [])

    (repo / "pkg" / ".gitignore").write_text("!out.log\n")
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is False

    (repo / "pkg" / ".gitignore").unlink()
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text("pkg/\n")
    (repo / ".gitignore").unlink()
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is True

    (repo / ".git" / "info" / "exclude").write_text("")
    (repo / "pkg" / "out.log").write_text("")
    (repo / ".gitignore").write_text("*.log\n")
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is True
    _git("add", "-f", "pkg/out.log", cwd=repo)
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is False


def test_ignore_answers_follow_the_global_excludes_file(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path)
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    assert _ignored_now(repo, "notes.tmp", monkeypatch)[0] is False

    (xdg / "git").mkdir(parents=True)
    (xdg / "git" / "ignore").write_text("*.tmp\n")
    assert _ignored_now(repo, "notes.tmp", monkeypatch)[0] is True


def test_a_directory_only_pattern_follows_the_path_kind(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (repo / ".gitignore").write_text("build/\n")
    assert _ignored_now(repo, "build", monkeypatch)[0] is False

    (repo / "build").mkdir()
    assert _ignored_now(repo, "build", monkeypatch)[0] is True


def test_the_checkout_root_is_answered_from_the_cache(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert _ignored_now(repo, "", monkeypatch)[0] is False
    assert _ignored_now(repo, "", monkeypatch) == (False, [])


def test_a_same_size_rewrite_inside_one_clock_tick_is_seen(
    tmp_path: Path, monkeypatch
) -> None:
    """Coarse file clocks keep size and mtime; the rule's content still differs."""
    repo = _repo(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    rules = repo / ".gitignore"
    rules.write_text("*.log\n")
    assert _ignored_now(repo, "out.log", monkeypatch)[0] is True
    assert _ignored_now(repo, "out.log", monkeypatch) == (True, [])

    status = rules.stat()
    with open(rules, "r+b") as handle:  # In place: same inode and size.
        handle.write(b"*.tmp\n")
    os.utime(rules, ns=(status.st_atime_ns, status.st_mtime_ns))
    assert rules.stat().st_size == status.st_size
    assert _ignored_now(repo, "out.log", monkeypatch) == (False, ["check-ignore"])


def test_renaming_a_rule_file_away_or_into_place_is_seen(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (repo / "pkg").mkdir()
    rules = repo / "pkg" / ".gitignore"
    rules.write_text("*.log\n")
    assert _ignored_now(repo, "pkg/out.log", monkeypatch)[0] is True
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (True, [])

    rules.rename(repo / "pkg" / "rules.txt")  # Renamed away: the rule is gone.
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (False, ["check-ignore"])

    (repo / "pkg" / "rules.txt").rename(rules)  # Renamed back into place.
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (True, ["check-ignore"])

    rules.unlink()  # Deleted.
    assert _ignored_now(repo, "pkg/out.log", monkeypatch) == (False, ["check-ignore"])
