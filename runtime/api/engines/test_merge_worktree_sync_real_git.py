"""Exercise post-review sync with real Git in isolated local repositories."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from yoke_contracts.testing.real_home_isolation import set_home
from yoke_core.domain.classify_dirty_files import classify_dirty_files
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from yoke_core.engines import merge_worktree


@pytest.fixture
def scratch(tmp_path_factory, monkeypatch):
    for name in tuple(os.environ):
        if name.upper().startswith("GIT_"):
            monkeypatch.delenv(name)
    root = tmp_path_factory.mktemp("merge-sync").resolve()
    home = root / "home"
    home.mkdir()
    set_home(monkeypatch, home)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    return root


class LocalRepo:
    def __init__(self, scratch: Path, name: str, origin: LocalRepo | None = None):
        self.path = scratch / name
        self.path.mkdir()
        self.origin = origin
        self.git_dir = self.path if origin is None else self.path / ".git"
        self._check_folder()
        assert not any(self.path.iterdir())
        flags = ("--bare",) if origin is None else ()
        self._git("-c", "init.templateDir=", "init", "--initial-branch=main", *flags)
        if origin is not None:
            self._check_repository()
            origin.guard()
            assert self._git("remote") == ""
            self._git("remote", "add", "origin", origin.path.as_posix())
            self.git("config", "--local", "user.name", "Merge Sync Tests")
            self.git("config", "--local", "user.email", "merge-sync@example.invalid")

    def _check_folder(self):
        assert self.path.is_dir() and self.path.resolve(strict=True) == self.path
        assert os.environ["HOME"] == str(self.path.parent / "home")
        assert os.environ["GIT_CONFIG_GLOBAL"] == os.devnull
        assert os.environ["GIT_CONFIG_NOSYSTEM"] == "1"
        assert os.environ["GIT_ALLOW_PROTOCOL"] == "file"
        assert {name.upper() for name in os.environ if name.upper().startswith("GIT_")} == {
            "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_ALLOW_PROTOCOL",
        }

    def _git(self, *args):
        self._check_folder()
        return subprocess.run(
            ["git", *args], cwd=self.path, check=True, capture_output=True,
            text=True, timeout=30,
        ).stdout.strip()

    def _check_repository(self):
        self._check_folder()
        assert self.git_dir.is_dir() and self.git_dir.resolve(strict=True) == self.git_dir
        assert (self.git_dir / "HEAD").is_file()
        assert Path(self._git("rev-parse", "--absolute-git-dir")).resolve() == self.git_dir
        assert Path(
            self._git("rev-parse", "--path-format=absolute", "--git-common-dir")
        ).resolve() == self.git_dir

    def guard(self):
        self._check_repository()
        if self.origin is None:
            assert self._git("remote") == ""
            assert self._git("rev-parse", "--is-bare-repository") == "true"
        else:
            assert self._git("remote").splitlines() == ["origin"]
            assert Path(self._git("rev-parse", "--show-toplevel")).resolve() == self.path
            for flags in (("--all",), ("--push", "--all")):
                assert self._git("remote", "get-url", *flags, "origin").splitlines() == [
                    self.origin.path.as_posix()
                ]
            self.origin.guard()

    def git(self, *args):
        self.guard()
        return self._git(*args)

    def write(self, path, text):
        (self.path / path).write_text(text, encoding="utf-8")

    def read(self, path):
        return (self.path / path).read_text(encoding="utf-8")

    def commit(self, path, text):
        self.write(path, text)
        self.git("add", "--", path)
        self.git("commit", "-m", f"Update {path}")

    def stashes(self):
        return self.git("stash", "list", "--format=%H").splitlines()

    def sync(self):
        original_run = merge_worktree._run_git

        def checked_run(args, *, cwd, **kwargs):
            assert Path(cwd).resolve(strict=True) == self.path
            self.guard()
            return original_run(args, cwd=cwd, **kwargs)

        ctx = MergeContext(
            args=MergeArgs(branch="incoming", target="main"),
            repo_root=str(self.path),
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(merge_worktree, "_run_git", checked_run)
            self.guard()
            return merge_worktree._sync_local_target(ctx)


def make_repo(scratch, prefix):
    origin = LocalRepo(scratch, f"{prefix}-origin.git")
    repo = LocalRepo(scratch, f"{prefix}-checkout", origin)
    repo.commit("separate.txt", "base\n")
    repo.git("push", "origin", "main")
    return repo


def land(repo, path, text):
    repo.git("checkout", "-b", "incoming", "main")
    repo.commit(path, text)
    repo.git("push", "origin", "HEAD:main")
    repo.git("checkout", "main")


def test_sync_leaves_unrelated_stash_with_untracked_submodule_file(scratch):
    repo = make_repo(scratch, "parent")
    submodule = make_repo(scratch, "submodule")
    submodule.origin.guard()
    repo.git(
        "-c", "protocol.file.allow=always", "submodule", "add",
        submodule.origin.path.as_posix(), "nested",
    )
    repo.git("commit", "-m", "Track nested submodule")
    repo.git("push", "origin", "main")
    land(repo, "landed.txt", "incoming\n")

    repo.write("unrelated.txt", "someone else's saved work\n")
    repo.git("stash", "push", "--include-untracked", "-m", "Unrelated local work")
    stash_ids = repo.stashes()
    assert len(stash_ids) == 1
    assert stash_ids[0] == repo.git("rev-parse", "refs/stash")
    repo.write("nested/local.txt", "untracked nested work\n")
    repo.guard()
    assert classify_dirty_files(repo_path=str(repo.path), exclude_worktrees=True) == ([], [])
    dirty_status = repo.git("status", "--porcelain")
    assert dirty_status.split() == ["M", "nested"]

    assert repo.sync() is True

    assert repo.stashes() == stash_ids, "sync popped the unrelated stash"
    assert repo.git("status", "--porcelain") == dirty_status
    assert not (repo.path / "unrelated.txt").exists()
    assert repo.read("nested/local.txt") == "untracked nested work\n"
    assert repo.read("separate.txt") == "base\n"
    assert repo.read("landed.txt") == "incoming\n"
    assert repo.git("rev-parse", "main") == repo.git("rev-parse", "origin/main")


def test_sync_refuses_to_overwrite_tracked_staged_and_untracked_edits(scratch, capsys):
    for kind in ("tracked", "staged", "untracked"):
        repo = make_repo(scratch, kind)
        path = "untracked.txt" if kind == "untracked" else "separate.txt"
        land(repo, path, "incoming\n")
        repo.write("saved.txt", "already stashed\n")
        repo.git("stash", "push", "--include-untracked", "-m", "Existing stash")
        repo.write(path, "local edit\n")
        if kind == "staged":
            repo.git("add", "--", path)
        head = repo.git("rev-parse", "HEAD")
        index = repo.git("ls-files", "--stage")
        stashes = repo.stashes()
        status = repo.git("status", "--porcelain")
        assert len(stashes) == 1

        assert repo.sync() is False, f"sync accepted an overlapping {kind} edit"

        error = capsys.readouterr().err
        assert "git merge --ff-only failed" in error
        assert "would be overwritten by merge" in error
        assert path in error
        assert repo.git("rev-parse", "HEAD") == head
        assert repo.git("ls-files", "--stage") == index
        assert repo.stashes() == stashes
        assert repo.git("status", "--porcelain") == status
        assert repo.read(path) == "local edit\n"


def test_sync_preserves_separate_staged_and_working_versions(scratch):
    for checkout in ("main", "other"):
        repo = make_repo(scratch, checkout)
        land(repo, "landed.txt", "incoming\n")
        if checkout == "other":
            repo.git("checkout", "-b", checkout, "main")
        repo.write("separate.txt", "staged version\n")
        repo.git("add", "--", "separate.txt")
        repo.write("separate.txt", "working version\n")
        head = repo.git("rev-parse", "HEAD")

        assert repo.sync() is True

        assert repo.git("show", ":separate.txt") == "staged version", (
            f"sync lost the separate staged version with {checkout} checked out"
        )
        assert repo.read("separate.txt") == "working version\n"
        assert repo.stashes() == []
        assert repo.git("rev-parse", "main") == repo.git("rev-parse", "origin/main")
        assert repo.git("branch", "--show-current") == checkout
        if checkout == "main":
            assert repo.read("landed.txt") == "incoming\n"
        else:
            assert repo.git("rev-parse", "HEAD") == head
            assert not (repo.path / "landed.txt").exists()
