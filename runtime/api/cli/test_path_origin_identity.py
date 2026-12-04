"""Setup never reads a local path origin as a GitHub repository."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yoke_cli.config import (
    existing_project_lookup,
    github_fork_access,
    onboard_local_checkout_identity,
    onboard_wizard_project_screens,
    project_clone_resume,
)

PATHS = ["/srv/origin.git", "//server/share"]
GITHUB = "https://github.com"


@pytest.mark.parametrize("web_url", [None, GITHUB])
@pytest.mark.parametrize("origin", PATHS)
def test_setup_lookup_ignores_a_path_origin(origin, web_url):
    assert (
        existing_project_lookup.normalize_github_repo(origin, web_url=web_url) == ""
    )


@pytest.mark.parametrize("origin", PATHS)
def test_setup_inspection_records_no_github_repository(tmp_path, monkeypatch, origin):
    monkeypatch.setattr(
        onboard_local_checkout_identity, "is_git_repo", lambda _path: True
    )
    monkeypatch.setattr(
        project_clone_resume, "is_exact_worktree_root", lambda _path: True
    )
    monkeypatch.setattr(project_clone_resume, "remote_url", lambda *_args: origin)
    monkeypatch.setattr(
        onboard_local_checkout_identity.project_git_transport,
        "git_current_branch",
        lambda _path: "main",
    )
    monkeypatch.setattr(
        onboard_local_checkout_identity.github_state,
        "clone_web_url",
        lambda _result: GITHUB,
    )
    result = SimpleNamespace()

    onboard_local_checkout_identity.inspect(result, str(tmp_path))

    assert result.project_checkout_origin_url == origin
    assert result.project_github_repo is None
    assert result.project_checkout_github_repo is None


@pytest.mark.parametrize("origin", PATHS)
def test_source_choice_does_not_name_a_path_as_a_repository(origin):
    prompt = onboard_wizard_project_screens.clone_outcome_prompt(
        origin, web_url=GITHUB
    )
    assert prompt.title == "Where should Yoke publish work from the source?"


@pytest.mark.parametrize("origin", PATHS)
def test_fork_refuses_a_path_origin(origin):
    assert github_fork_access.unavailable_reason({}, origin).startswith(
        "fork_source_invalid"
    )
