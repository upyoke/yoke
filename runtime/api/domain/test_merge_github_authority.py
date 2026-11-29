"""A merge names the GitHub authority it needs before it starts, and proves
its landed commit under that same authority."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from yoke_core.domain import merge_github_authority as authority_module
from yoke_core.domain import project_github_auth as project_auth
from yoke_core.domain import standalone_item_merge as merge_boundary
from yoke_core.domain import standalone_item_merge_post_push as post_push
from yoke_core.domain import standalone_post_push_ci as push_ci
from yoke_core.domain import standalone_post_push_policy as push_policy
from yoke_core.domain.merge_github_authority import (
    DIRECT_MERGE_ROUTE,
    PULL_REQUEST_MERGE_ROUTE,
    classify_merge_authority,
    merge_reaches_github,
)
from yoke_core.domain.project_github_auth_models import (
    GITHUB_AUTHORITY_INSTALLATION,
    GITHUB_AUTHORITY_USER,
)
from yoke_core.engines import merge_worktree
from yoke_core.domain import merge_github_rest as merge_worktree_pr_rest
from yoke_core.engines import merge_worktree_runner
from yoke_core.engines.merge_worktree import MergeArgs, MergeContext


@pytest.fixture(autouse=True)
def _connected_merge(monkeypatch):
    monkeypatch.setattr(
        authority_module.control_plane_transport,
        "relay",
        lambda *a: {
            "binding": {"status": "active"},
            "installation": {"status": "active"},
        },
    )


class TestClassification:
    """Each route names one authority and the permission it exercises."""

    def test_direct_merge_is_installation_authorized(self) -> None:
        classified = classify_merge_authority(local_merge=True)
        assert classified.route == DIRECT_MERGE_ROUTE
        assert classified.authority == GITHUB_AUTHORITY_INSTALLATION
        assert classified.user_authorization_required is False
        assert dict(classified.permissions) == {
            "actions": "read",
            "checks": "read",
            "contents": "read",
        }
        assert "direct merge" in classified.describe()

    def test_pull_request_merge_requires_user_authorization(self) -> None:
        classified = classify_merge_authority(local_merge=False)
        assert classified.route == PULL_REQUEST_MERGE_ROUTE
        assert classified.authority == GITHUB_AUTHORITY_USER
        assert classified.user_authorization_required is True
        assert dict(classified.permissions) == {"pull_requests": "write"}
        assert "user authorization" in classified.describe()

    def test_only_a_merge_that_leaves_the_machine_needs_admitting(
        self,
        monkeypatch,
    ) -> None:
        monkeypatch.setattr(authority_module.git, "has_remote", lambda _root: True)
        monkeypatch.setattr(
            "yoke_core.domain.review_landing.sign_in_kind", lambda _root: ("yoke-app", "")
        )
        assert merge_reaches_github(
            local_merge=False,
            standalone=False,
            repo_root="/repo",
            project="yoke",
        )
        # A review the developer's gh or glab opens never touches the App.
        monkeypatch.setattr(
            "yoke_core.domain.review_landing.sign_in_kind", lambda _root: ("gh", "")
        )
        assert not merge_reaches_github(
            local_merge=False,
            standalone=False,
            repo_root="/repo",
            project="yoke",
        )
        assert merge_reaches_github(
            local_merge=True,
            standalone=True,
            repo_root="/repo",
            project="yoke",
        )
        assert not merge_reaches_github(
            local_merge=True,
            standalone=False,
            repo_root="/repo",
            project="yoke",
        )

    def test_a_remoteless_checkout_never_reaches_github(self, monkeypatch) -> None:
        monkeypatch.setattr(authority_module.git, "has_remote", lambda _root: False)
        assert not merge_reaches_github(
            local_merge=True,
            standalone=True,
            repo_root="/repo",
            project="yoke",
        )


class TestPostPushProofUsesTheMergesAuthority:
    """The proof after a landed merge asks for the authority that landed it."""

    def test_check_runs_are_read_under_the_authority_it_is_given(
        self,
        monkeypatch,
    ) -> None:
        seen: dict[str, object] = {}

        def _resolve(_ctx, *, required_permissions, required_authority):
            seen["permissions"] = dict(required_permissions)
            seen["authority"] = required_authority
            return SimpleNamespace(repo="upyoke/yoke", token="tok")

        monkeypatch.setattr(push_ci, "resolve_auth", _resolve)
        monkeypatch.setattr(
            push_ci,
            "request_with_retry",
            lambda _request, **_k: SimpleNamespace(
                body={"total_count": 0, "workflow_runs": []},
            ),
        )

        runs, error = post_push.read_check_runs(
            "yoke",
            "abc123",
            GITHUB_AUTHORITY_INSTALLATION,
        )

        assert error == ""
        assert runs == ()
        assert seen == {
            "permissions": {"actions": "read", "checks": "read", "contents": "read"},
            "authority": GITHUB_AUTHORITY_INSTALLATION,
        }

    @pytest.mark.parametrize("workflow", ["ci.yml", ""])
    def test_a_direct_landing_proves_itself_under_installation_authority(
        self,
        monkeypatch,
        tmp_path,
        workflow,
    ) -> None:
        seen: list[str] = []
        monkeypatch.setattr(push_policy, "project_ci_workflow_file", lambda _p: workflow)
        monkeypatch.setattr(post_push.git, "git_out", lambda *_a: "m" * 40)
        monkeypatch.setattr(post_push.git, "has_remote", lambda *_a: True)
        monkeypatch.setattr(post_push, "verified_target_sha", lambda *_a: "m" * 40)
        monkeypatch.setattr(
            post_push,
            "verified_landing_identity",
            lambda *args: args[3] if len(args) > 3 and args[3] else args[1],
        )
        monkeypatch.setattr(post_push, "github_merge_enabled", lambda *_a: True)
        monkeypatch.setattr(post_push, "fast_forward_main_checkout", lambda *_a: "")
        monkeypatch.setattr(merge_boundary.git, "branch_exists", lambda *_a: True)
        monkeypatch.setattr(merge_boundary.git, "head_of", lambda *_a: "c" * 40)
        monkeypatch.setattr(merge_boundary.git, "changed_files", lambda *_a: ("f.py",))
        # The lane is not on origin yet; the engine delivers it directly.
        monkeypatch.setattr(merge_boundary.git, "is_ancestor", lambda *_a: False)
        monkeypatch.setattr(
            merge_boundary.receipts, "record_before_landing", lambda *_a, **_k: ""
        )
        monkeypatch.setattr(merge_boundary, "_run_merge_engine", lambda **_k: (0, ""))
        monkeypatch.setattr(
            merge_boundary, "stamp_merged_at", lambda _item, **_kwargs: None
        )
        # The candidate and its prior receipt share the proved remote tip.
        monkeypatch.setattr(
            merge_boundary.receipts,
            "load",
            lambda *_a, **_k: merge_boundary.receipts.MergeReceipt(
                branch="YOK-1",
                target="main",
                commit_sha="c" * 40,
                merge_sha="m" * 40,
            ),
        )
        monkeypatch.setattr(post_push.receipts, "record", lambda *_a, **_k: "")
        monkeypatch.setattr(
            post_push,
            "await_post_push_checks",
            lambda _project, _sha, authority: (
                seen.append(authority) or post_push.PostPushVerdict("no_checks")
            ),
        )

        monkeypatch.setattr(
            post_push,
            "read_check_runs",
            lambda _project, _sha, authority: (seen.append(authority) or (), ""),
        )

        outcome = merge_boundary.merge_standalone_branch(
            item_id=7,
            branch="YOK-1",
            commit_sha="c" * 40,
            target="main",
            repo_root=str(tmp_path),
            project="yoke",
            local_merge=True,
        )

        assert outcome.ok
        assert seen == [GITHUB_AUTHORITY_INSTALLATION]


class TestAdmissionRunsBeforeTheBranchLands:
    """A direct standalone merge is admitted before it can land anything."""

    def _repo_with_remote(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        for command in (
            ["init", "-q", str(repo)],
            ["-C", str(repo), "config", "user.name", "T"],
            ["-C", str(repo), "config", "user.email", "t@e"],
        ):
            subprocess.run(["git", *command], check=True, capture_output=True)
        (repo / "README.md").write_text("init\n")
        subprocess.run(
            ["git", "-C", str(repo), "add", "README.md"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "init"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", "origin", str(repo)],
            check=True,
            capture_output=True,
        )
        return repo

    def test_unauthorized_direct_merge_refuses_before_any_merge_work(
        self,
        monkeypatch,
        tmp_path,
    ) -> None:
        repo = self._repo_with_remote(tmp_path)
        messages: list[str] = []
        ctx = MergeContext(args=MergeArgs(branch="YOK-1"), project="yoke")
        ctx.repo_root = str(repo)
        ctx.worktree_path = str(repo)
        ctx.yoke_repo_root = str(repo)

        monkeypatch.setattr(
            merge_worktree,
            "_print",
            lambda msg="", err=False: messages.append(msg),
        )
        monkeypatch.setattr(merge_worktree, "validate_args", lambda _args: None)
        monkeypatch.setattr(merge_worktree, "resolve_context", lambda _args: ctx)
        monkeypatch.setattr(
            merge_worktree,
            "preflight_checks",
            lambda _ctx: pytest.fail("admission must refuse before merge work"),
        )

        def _unauthorized(*_a, **_k):
            raise project_auth.UserAuthorizationUnavailable(
                "yoke",
                "local GitHub App user authorization is unavailable",
            )

        monkeypatch.setattr(
            merge_worktree_pr_rest,
            "resolve_project_github_auth",
            _unauthorized,
        )

        exit_code = merge_worktree_runner.run(
            MergeArgs(branch="YOK-1", local_merge=True, standalone=True),
        )

        assert exit_code == 1
        refusal = "\n".join(messages)
        assert "user_authorization_unavailable" in refusal
        assert "Requires: direct merge" in refusal


class TestBindingConnectivity:
    @pytest.mark.parametrize("sync_mode", ["disabled", "bidirectional"])
    @pytest.mark.parametrize(
        "binding_status,installation_status,connected",
        [
            ("active", "active", True),
            ("revoked", "active", False),
            ("active", "suspended", False),
            (None, None, False),
        ],
    )
    def test_connectivity_uses_active_app_binding(
        self, monkeypatch, sync_mode, binding_status, installation_status, connected
    ):
        seen = []

        def relay(function, payload):
            seen.append((function, payload))
            return {
                "github_sync_mode": sync_mode,
                "binding": {"status": binding_status} if binding_status else None,
                "installation": {"status": installation_status}
                if installation_status
                else None,
            }

        monkeypatch.setattr(authority_module.control_plane_transport, "relay", relay)
        monkeypatch.setattr(authority_module.git, "has_remote", lambda _: True)
        assert authority_module.github_merge_enabled("sample") is connected
        assert (
            merge_reaches_github(
                local_merge=True, standalone=True, repo_root="/repo", project="sample"
            )
            is connected
        )
        assert seen[0] == ("projects.github_binding.status", {"project": "sample"})
