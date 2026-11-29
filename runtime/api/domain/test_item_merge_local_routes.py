"""Which target a merge route touches before the host accepts a landing."""

from __future__ import annotations

from types import SimpleNamespace

from runtime.api.domain.standalone_merge_simulation_support import git, make_checkout
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from yoke_core.engines import merge_worktree_post_local as integration


def test_local_checkout_refusal_does_not_merge_the_lane(monkeypatch):
    calls = []

    def run(args, **_kw):
        calls.append(args)
        return SimpleNamespace(
            returncode=1, stderr="main checked out elsewhere", stdout=""
        )

    parent = SimpleNamespace(_print=lambda *_a, **_kw: None, _run_git=run)
    monkeypatch.setattr(integration, "_parent", lambda: parent)
    ctx = MergeContext(
        args=MergeArgs(branch="ITEM-1", target="main", standalone=False),
        repo_root="/mapped/lane",
    )
    assert integration.do_local_merge(ctx) == 1
    assert calls == [["checkout", "main"]]


def test_standalone_delivery_never_checks_out_or_merges_the_target(monkeypatch):
    calls = []

    def run(args, **_kw):
        calls.append(args)
        return SimpleNamespace(returncode=1, stderr="must not run", stdout="")

    parent = SimpleNamespace(_print=lambda *_a, **_kw: None, _run_git=run)
    monkeypatch.setattr(integration, "_parent", lambda: parent)
    monkeypatch.setattr(
        "yoke_core.engines.merge_worktree_direct_delivery.deliver", lambda _ctx: 7
    )
    ctx = MergeContext(
        args=MergeArgs(branch="ITEM-1", target="main", standalone=True),
        repo_root="/mapped/lane",
    )
    assert integration.do_local_merge(ctx) == 7
    assert calls == []


def test_checkout_mapping_to_a_relocated_lane_resolves_owning_main(
    tmp_path, monkeypatch
):
    from yoke_core.domain import standalone_item_merge_checkout as checkout_resolution
    from yoke_core.domain import worktree_preflight_repo_resolution as routing
    from yoke_core.engines import done_transition_gates as gates

    repo = make_checkout(tmp_path)
    lane = tmp_path / "relocated-lane"
    git(repo, "worktree", "add", str(lane), "ITEM-1")
    monkeypatch.setattr(
        routing,
        "resolve_preflight_lane_target",
        lambda **_kw: SimpleNamespace(
            error="", repo_root=str(lane), project_slug="sample"
        ),
    )
    monkeypatch.setattr(gates, "_resolve_default_branch", lambda *_a: "main")
    monkeypatch.setattr(gates, "_get_base_branch", lambda *_a: "main")
    resolved, target = checkout_resolution.resolve_checkout({}, "")
    assert resolved == repo and target == "main"
