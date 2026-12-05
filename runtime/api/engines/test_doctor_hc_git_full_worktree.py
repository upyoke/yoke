"""Doctor HC tests for worktree-health and stale-remote-branches checks.

Delegated-sync and gh-orphan-detection tests live in test_doctor_hc_git_full.py.
Wrong-repo/orphaned-active-items tests live in test_doctor_hc_git_full_repos.py.
Orphaned-gh-issues tests live in test_doctor_hc_git_full_orphans.py.

Schema scaffolding is shared via _doctor_hc_git_test_helpers (private module).
"""

from __future__ import annotations

import pytest

from pathlib import Path
from unittest.mock import patch

from runtime.api.engines._doctor_hc_git_test_helpers import (
    _completed,
    _insert_item,
    _make_conn,
    _result,
    _run_hc,
    _seed_project,
)
from yoke_core.engines.doctor import (
    DoctorArgs,
    _should_run_hc,
    HEALTH_CHECKS,
    hc_stale_remote_branches,
    hc_worktree_health,
)


@pytest.fixture(autouse=True)
def _projects_map_to_a_checkout(monkeypatch, tmp_path):
    """Each project's checkout is mapped; tests narrow it where they need to."""
    from yoke_core.engines import doctor_hc_worktrees_branches

    monkeypatch.setattr(
        doctor_hc_worktrees_branches,
        "checkout_for_project_id",
        lambda project_id: str(tmp_path),
    )


class TestWorktreeHealth:
    """Tests for hc_worktree_health."""

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_clean_done_item_passes(self, mock_run, mock_root, mock_remote):
        """T1: PASS state -- clean done item produces PASS."""
        mock_run.side_effect = [
            # git worktree list --porcelain
            _completed(stdout=("worktree /fake/repo\nbranch refs/heads/main\n\n")),
            _completed(stdout="main\n"),  # local branch inventory
            _completed(stdout=""),  # deploy-run driver worktree list
        ]
        conn = _make_conn()
        conn.execute(
            "INSERT INTO items (id, title, workflow_id, workflow_version_id, status) "
            "VALUES (10, 'Done item', 'issue', (SELECT current_version_id FROM workflows WHERE id='issue'), 'done')"
        )
        with patch.object(Path, "is_dir", return_value=False):
            rec = _run_hc(hc_worktree_health, conn)
        assert _result(rec).result == "PASS"

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_stale_local_branch(self, mock_run, mock_root, mock_remote):
        """T2: Stale local branch for done item."""
        mock_run.side_effect = [
            # git worktree list --porcelain
            _completed(stdout=("worktree /fake/repo\nbranch refs/heads/main\n\n")),
            # One local branch inventory includes the stale branch.
            _completed(stdout="main\nYOK-20\n"),
            # git worktree list for the deploy-run driver pass (none here)
            _completed(stdout=""),
            _completed(stdout=""),  # git remote
            _completed(stdout=""),  # git worktree list for assessment
        ]
        conn = _make_conn()
        conn.execute(
            "INSERT INTO items (id, title, workflow_id, workflow_version_id, status) "
            "VALUES (20, 'Done item', 'issue', (SELECT current_version_id FROM workflows WHERE id='issue'), 'done')"
        )
        conn.execute(
            "INSERT INTO item_worktrees "
            "(id, item_id, branch, path, lane_role, state, "
            "created_at, updated_at, released_at) VALUES "
            "(1, 20, 'YOK-20', NULL, 'implementation', 'released', "
            "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', "
            "'2026-01-01T00:00:00Z')"
        )
        with patch.object(Path, "is_dir", return_value=False):
            rec = _run_hc(hc_worktree_health, conn)
        assert _result(rec).result == "WARN"
        assert "Stale local branch" in _result(rec).detail
        assert "YOK-20" in _result(rec).detail

    @patch("yoke_cli.config.credentialed_git.run")
    @patch("yoke_core.engines.doctor_report._resolve_repo_root", return_value=None)
    @patch("yoke_core.engines.doctor_report._run")
    def test_dirty_worktree_warns(self, mock_run, mock_root, mock_remote, tmp_path):
        """T9: Dirty worktree detected via git worktree list."""
        lane = tmp_path / "YOK-9999"
        lane.mkdir()
        (lane / ".git").touch()
        mock_run.side_effect = [
            _completed(
                stdout=(
                    "worktree /fake/repo\n"
                    "branch refs/heads/main\n"
                    "\n"
                    f"worktree {lane}\n"
                    "branch refs/heads/YOK-9999\n"
                    "\n"
                )
            ),
            _completed(stdout="main\nYOK-9999\n"),
            _completed(stdout=" M file.py\n"),  # dirty
        ]
        conn = _make_conn()
        conn.execute(
            "INSERT INTO items (id, title, workflow_id, workflow_version_id, status) "
            "VALUES (42, 'Active item', 'issue', (SELECT current_version_id FROM workflows WHERE id='issue'), 'implementing')"
        )
        with patch.object(Path, "is_dir", return_value=True):
            rec = _run_hc(hc_worktree_health, conn)
        assert _result(rec).result == "WARN"
        assert (
            "holds content cleanup preserves (unignored changes present: file.py)"
            in _result(rec).detail
        )

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_non_done_items_excluded(self, mock_run, mock_root, mock_remote):
        """T7: Non-done items excluded -- active item with branch not flagged as stale."""
        mock_run.return_value = _completed(
            stdout=("worktree /fake/repo\nbranch refs/heads/main\n\n")
        )
        conn = _make_conn()
        conn.execute(
            "INSERT INTO items (id, title, workflow_id, workflow_version_id, status) "
            "VALUES (70, 'Active item', 'issue', (SELECT current_version_id FROM workflows WHERE id='issue'), 'implementing')"
        )
        rec = _run_hc(hc_worktree_health, conn)
        detail = _result(rec).detail or ""
        assert "YOK-70" not in detail or _result(rec).result == "PASS"


class TestStaleRemoteBranches:
    """Tests for hc_stale_remote_branches."""

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_no_stale_branches_passes(self, mock_run, mock_root, mock_remote):
        """T1: PASS when no remote branches for done items."""
        conn = _make_conn()
        _seed_project(conn, "yoke")
        _insert_item(conn, 10, "Done item", workflow_id="issue", status="done")
        mock_run.return_value = _completed()  # origin remote exists
        mock_remote.side_effect = [
            _completed(stdout=""),  # ls-remote for yoke
            _completed(stdout=""),  # ls-remote for default
        ]
        rec = _run_hc(hc_stale_remote_branches, conn)
        assert _result(rec).result == "PASS"

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_stale_branch_warns(self, mock_run, mock_root, mock_remote):
        """T2: Stale remote branch YOK-N detected for done item."""
        conn = _make_conn()
        _seed_project(conn, "yoke")
        _insert_item(conn, 20, "Done item", workflow_id="issue", status="done")
        mock_run.return_value = _completed()  # origin remote exists
        mock_remote.side_effect = [
            _completed(stdout="abc123\trefs/heads/YOK-20\n"),
            _completed(stdout="abc123\trefs/heads/YOK-20\n"),
        ]
        rec = _run_hc(hc_stale_remote_branches, conn)
        assert _result(rec).result == "WARN"
        assert "YOK-20" in _result(rec).detail

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_active_item_not_flagged(self, mock_run, mock_root, mock_remote):
        """T3: Active item with remote branch NOT flagged."""
        conn = _make_conn()
        _seed_project(conn, "yoke")
        _insert_item(
            conn, 50, "Active item", workflow_id="issue", status="implementing"
        )
        mock_run.return_value = _completed()  # origin remote exists
        mock_remote.side_effect = [
            _completed(stdout="abc123\trefs/heads/YOK-50\n"),
            _completed(stdout="abc123\trefs/heads/YOK-50\n"),
        ]
        rec = _run_hc(hc_stale_remote_branches, conn)
        detail = _result(rec).detail or ""
        assert "YOK-50" not in detail

    @patch("yoke_cli.config.credentialed_git.run")
    @patch(
        "yoke_core.engines.doctor_report._resolve_repo_root", return_value="/fake/repo"
    )
    @patch("yoke_core.engines.doctor_report._run")
    def test_cancelled_item_flagged(self, mock_run, mock_root, mock_remote):
        """T6: Cancelled item with remote branch IS flagged."""
        conn = _make_conn()
        _seed_project(conn, "yoke")
        _insert_item(conn, 60, "Cancelled", workflow_id="issue", status="cancelled")
        mock_run.return_value = _completed()  # origin remote exists
        mock_remote.side_effect = [
            _completed(stdout="abc123\trefs/heads/YOK-60\n"),
            _completed(stdout="abc123\trefs/heads/YOK-60\n"),
        ]
        rec = _run_hc(hc_stale_remote_branches, conn)
        assert _result(rec).result == "WARN"
        assert "YOK-60" in _result(rec).detail

    def test_quick_mode_skips(self):
        """T7: HC-stale-remote-branches skipped in --quick mode."""
        args = DoctorArgs(quick=True)
        assert not _should_run_hc("stale-remote-branches", args)

    def test_warn_severity_not_fail(self):
        """T9: HC-stale-remote-branches issues appear as WARN severity."""
        # Verified by the above tests that produce WARN, not FAIL
        slugs = {hc.slug for hc in HEALTH_CHECKS}
        assert "stale-remote-branches" in slugs
        hc = [h for h in HEALTH_CHECKS if h.slug == "stale-remote-branches"][0]
        assert hc.github_dependent
