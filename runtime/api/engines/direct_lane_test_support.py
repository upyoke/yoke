"""A real lane, main checkout and bare remote for direct-delivery tests."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from runtime.api.domain.standalone_merge_simulation_support import git
from runtime.api.engines.local_merge_test_support import make_local_checkout
from yoke_core.domain import lane_head_record
from yoke_core.domain import standalone_item_merge as boundary
from yoke_core.domain import standalone_item_merge_post_push as post_push
from yoke_core.engines import merge_worktree as engine
from yoke_core.engines import merge_worktree_prepare_preflight as preflight
from yoke_core.engines import merge_worktree_prepare_state as prepare

RULE = "GH013: Repository rule violations found for refs/heads/main."


@dataclass
class Landing:
    """The checkouts, and what the checks and the saved lane head saw."""

    repo: Path
    lane: Path
    remote: Path
    other: Path
    ctx: object
    checked: list[str] = field(default_factory=list)
    recorded: list[str] = field(default_factory=list)

    def state(self) -> dict[str, str]:
        return {
            "lane branch": git(self.lane, "branch", "--show-current"),
            "lane head": git(self.lane, "rev-parse", "HEAD"),
            "lane status": git(self.lane, "status", "--porcelain"),
            "main": git(self.repo, "rev-parse", "main"),
            "main checkout": git(self.repo, "branch", "--show-current"),
            "main status": git(self.repo, "status", "--porcelain"),
            "stashes": git(self.repo, "stash", "list"),
        }

    def hook(self, body: str) -> None:
        """Install the remote's pre-receive hook; ``body`` sees each main update."""
        path = self.remote / "hooks" / "pre-receive"
        path.write_text(
            "#!/bin/sh\nwhile read old new ref; do\n"
            '[ "$ref" = refs/heads/main ] || continue\n'
            f"{body}\ndone\n",
            newline="\n",
        )
        path.chmod(0o755)

    def refuse(self) -> None:
        self.hook(f"echo '{RULE}' >&2\nexit 1")

    def advance(self, name: str = "concurrent.txt", text: str = "x\n") -> str:
        """Another clone lands on the remote's main."""
        git(self.other, "pull", "-q", "--ff-only", "origin", "main")
        (self.other / name).write_text(text)
        git(self.other, "add", name)
        git(self.other, "commit", "-q", "-m", f"add {name}")
        git(self.other, "push", "-q", "origin", "main")
        return git(self.other, "rev-parse", "HEAD")

    def merge(self):
        return boundary.merge_standalone_branch(
            item_id=7,
            branch="finished",
            commit_sha=git(self.repo, "rev-parse", "finished"),
            target="main",
            repo_root=str(self.repo),
            project="local-project",
            local_merge=True,
        )


def make_landing(monkeypatch, tmp_path: Path) -> Landing:
    """The engine's own preparation, merge and delivery; only checks are stubbed."""
    repo, lane, ctx = make_local_checkout(monkeypatch, tmp_path, "no-remote")
    remote, other = tmp_path / "origin.git", tmp_path / "other"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    git(other, "config", "user.name", "Other")
    git(other, "config", "user.email", "other@example.invalid")
    landing = Landing(repo, lane, remote, other, ctx)

    def check(_ctx):
        landing.checked.append(git(lane, "rev-parse", "HEAD"))

    def record(_project, checkout, **_kwargs):
        landing.recorded.append(git(Path(checkout), "rev-parse", "HEAD"))
        return ""

    monkeypatch.setattr(engine, "preflight_checks", preflight.preflight_checks)
    for name in ("check_and_clean_root_dirty_state", "_stash_classify_gate"):
        monkeypatch.setattr(engine, name, getattr(prepare, name))
    monkeypatch.setattr(engine, "run_tests", check)
    monkeypatch.setattr(lane_head_record, "record_lane_head", record)
    monkeypatch.setattr(
        post_push,
        "await_post_push_checks",
        lambda *_a: post_push.PostPushVerdict("no_checks"),
    )
    monkeypatch.setattr(post_push, "fast_forward_main_checkout", lambda *_a: "")
    monkeypatch.setattr(boundary.receipts, "record_failure", lambda *_a, **_kw: "")
    return landing
