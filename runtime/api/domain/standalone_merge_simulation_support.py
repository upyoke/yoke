"""Shared scaffolding for suites that drive the merge with no control plane.

These suites run the standalone merge boundary -- some of it through
``standalone_item_merge_cli`` end to end -- against a real git checkout
while stubbing the collaborators that would otherwise reach a database.
Plain functions rather than fixtures, so each suite binds them to its own
fixture names without shadowing them.
"""

from __future__ import annotations

import io
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain import standalone_item_merge as sim


def git(repo: Path, *args: str) -> str:
    """Run one git command in ``repo`` and return its trimmed stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def merge(repo: Path, *, item_id: int = 7, branch: str = "ITEM-1"):
    """Land ``branch`` through the standalone engine, bound to its head."""
    return sim.merge_standalone_branch(
        project="yoke",
        item_id=item_id,
        branch=branch,
        target="main",
        repo_root=str(repo),
        commit_sha=git(repo, "rev-parse", branch),
    )


def integrate_candidate(*, after_fetch=None, **kwargs) -> tuple[int, str]:
    """Stub the engine's checks; merge and land through its real detached lane.

    Like the engine, this fetches the target, merges it on the lane's detached
    HEAD, seals that commit and hands it to :func:`deliver`. The lane folder
    lives only for this call, so suites keep using one checkout. The exit code
    and captured stdout are what the standalone boundary reads.
    ``after_fetch`` runs between the fetch and the push: what another landing
    does to the host while this merge's checks run.
    """
    from yoke_core.domain.merge_context import MergeArgs, MergeContext
    from yoke_core.engines import merge_worktree_direct_lane as direct_lane
    from yoke_core.engines.merge_worktree_base import target_ref
    from yoke_core.engines.merge_worktree_direct_delivery import deliver

    repo = Path(kwargs["repo_root"])
    if git(repo, "remote"):
        git(repo, "fetch", "origin", kwargs["target"])
    lane = repo.parent / f"lane-{kwargs['branch']}"
    git(repo, "worktree", "add", "-q", str(lane), kwargs["branch"])
    ctx = MergeContext(
        args=MergeArgs(
            branch=kwargs["branch"],
            source_sha=kwargs["source_sha"],
            target=kwargs["target"],
            standalone=True,
            local_merge=True,
            resume_command=kwargs.get("resume_command", ""),
        ),
        repo_root=str(repo),
        yoke_repo_root=str(repo),
        worktree_path=str(lane),
    )
    out = io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            assert direct_lane.enter(ctx) == 0, out.getvalue()
            git(lane, "merge", "--no-edit", target_ref(ctx))
            direct_lane.seal(ctx)
            if after_fetch is not None:
                after_fetch()
            code = deliver(ctx)
    finally:
        git(repo, "worktree", "remove", "--force", str(lane))
    return code, out.getvalue()


def make_checkout(tmp_path: Path) -> Path:
    """A checkout with a base branch and one item branch ahead of it."""
    root = tmp_path / "checkout"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@test.com")
    git(root, "config", "user.name", "Test")
    (root / "base.txt").write_text("base\n")
    git(root, "add", "base.txt")
    git(root, "commit", "-m", "base")

    git(root, "checkout", "-b", "ITEM-1")
    (root / "feature.txt").write_text("feature\n")
    git(root, "add", "feature.txt")
    git(root, "commit", "-m", "feature")
    git(root, "checkout", "main")
    return root


def stub_receipts(monkeypatch: Any) -> None:
    """Keep a suite on git state alone.

    The durable receipt and the retry paths that read it back have their own
    suite (``test_standalone_item_merge_crash_retry``); here an unstubbed
    ledger would only add control-plane calls to assertions about the merge.
    """
    monkeypatch.setattr(receipts, "record", lambda *_a, **_k: "")
    monkeypatch.setattr(receipts, "load", lambda *_a, **_k: None)
    monkeypatch.setattr(receipts, "record_failure", lambda *_a, **_k: "")


def stub_candidate_review(monkeypatch: Any) -> None:
    """Answer the landing gates the way a clear item does.

    The candidate review and the integration dependency gate ask the control
    plane before either landing route; an item with no selected review and no
    unmerged predecessor is what these cases are about, and each gate has its
    own suites.
    """
    from yoke_core.domain import merge_queue_route_selection as selection

    monkeypatch.setattr(selection, "candidate_review_refusal", lambda **_kw: "")
    monkeypatch.setattr(selection, "integration_dependency_refusal", lambda **_kw: "")


__all__ = [
    "git",
    "make_checkout",
    "integrate_candidate",
    "merge",
    "stub_candidate_review",
    "stub_receipts",
]
