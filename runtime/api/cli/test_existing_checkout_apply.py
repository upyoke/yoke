"""Apply keeps an existing checkout's chosen branch, origin and contents."""

from __future__ import annotations

import pytest

from runtime.api.cli.yoke_operations_cli_project_clone_outcome_test_support import (
    _clone_into,
    _git,
    _seed_bare_source,
)
from yoke_cli.config import (
    github_publish,
    onboard_project,
    project_clone_resume,
    project_onboard,
    project_onboard_clone,
)
from yoke_cli.config import project_clone_support as clone
from yoke_cli.config.onboard_apply_report_metadata import safe_remote_url
from yoke_cli.config.project_git_remote_url import existing_checkout_origin
from yoke_cli.config.project_onboard_support import ProjectOnboardError
from yoke_cli.config.project_publish_support import PublishRequest


@pytest.fixture
def applied(tmp_path, monkeypatch):
    """Run the project Apply for a feature-branch checkout; capture its payload."""
    source = _seed_bare_source(tmp_path, "source")
    root = _clone_into(tmp_path, source, "widgets")
    _git(root, "switch", "-c", "feature")
    payloads: list[dict] = []
    outcomes: list = []
    monkeypatch.setattr(
        project_onboard_clone, "prepare_clone_plan", lambda plan, *_a, **_k: plan
    )
    monkeypatch.setattr(
        project_onboard,
        "dispatch",
        lambda _function, payload, _config: payloads.append(dict(payload)) or {},
    )
    monkeypatch.setattr(
        project_onboard.progress_steps, "record_mutated_repository",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        project_onboard.project_onboard_apply, "finish_after_dispatch",
        lambda **kwargs: outcomes.append(kwargs["clone_outcome"]) or {},
    )
    monkeypatch.setattr(project_onboard, "_finish_github_binding", lambda *_a: None)
    monkeypatch.setattr(
        project_onboard, "_resumable_clone",
        lambda *_a, **_k: pytest.fail("Setup tried to clone an existing checkout"),
    )

    def run(plan, remote_url=None):
        onboard_project.project_report(
            config_path=tmp_path / "config.json",
            apply=True,
            inputs={
                "mode": onboard_project.PROJECT_MODE_LOCAL_CHECKOUT,
                "checkout": str(root), "remote_url": remote_url or str(source),
                "clone": plan, "slug": "widgets", "name": "Widgets",
                "default_branch": "main", "public_item_prefix": "WID",
                "github_adoption": "disabled",
            },
        )
        return payloads[0], outcomes[0]

    return run, root, source


@pytest.mark.parametrize(
    "choice", [clone.CLONE_OUTCOME_SOURCE, clone.CLONE_OUTCOME_JUST_CLONE]
)
def test_apply_leaves_the_checkout_unchanged_for_source_choices(applied, choice):
    run, root, source = applied
    config = (root / ".git/config").read_bytes()
    refs = _git(root, "for-each-ref")

    payload, outcome = run(clone.ClonePlan(outcome=choice))

    assert payload["default_branch"] == "main"
    assert outcome.branch is None

    assert (root / ".git/config").read_bytes() == config
    assert _git(root, "for-each-ref") == refs
    assert _git(root, "branch", "--show-current") == "feature"
    assert _git(root, "remote", "get-url", "origin") == str(source)


def test_apply_keeps_the_branch_for_fork(applied, monkeypatch):
    run, root, _source = applied
    remote = "git@github.com:acme/widgets.git"
    _git(root, "remote", "set-url", "origin", remote)
    monkeypatch.setattr(
        github_publish, "fork_repo",
        lambda *_a, **_k: {"full_name": "octocat/widgets", "private": False},
    )

    payload, outcome = run(
        clone.ClonePlan(
            outcome=clone.CLONE_OUTCOME_FORK, fallback_token="FAKETOKEN",
            fork_allowed=True,
        ),
        remote,
    )

    assert outcome.github_repo == "octocat/widgets"
    assert payload["default_branch"] == "main"
    assert outcome.branch is None


@pytest.mark.parametrize("main", ["different", "missing"])
@pytest.mark.parametrize("kind", ["new", "existing", "resumed"])
def test_duplicate_checks_and_saves_the_branch_it_pushes(
    applied, tmp_path, monkeypatch, kind, main
):
    run, root, source = applied
    _git(root, "commit", "--allow-empty", "-m", "feature work")
    _git(root, "push", "origin", "feature")
    if main == "missing":
        _git(root, "branch", "-D", "main")
    mine = tmp_path / "mine.git"
    _git(tmp_path, "init", "--bare", str(mine))
    if kind == "resumed":
        _git(root, "remote", "rename", "origin", "upstream")
        _git(root, "remote", "add", "origin", str(mine))
    monkeypatch.setattr(
        project_onboard_clone, "https_remote", lambda *_a, **_k: str(mine)
    )
    monkeypatch.setattr(clone, "run_git", lambda cwd, *args, **_k: _git(cwd, *args))
    calls: list[tuple[str, str | None]] = []
    for name in ("create_repo", "verify_existing_repo", "verify_resumable_repo"):
        monkeypatch.setattr(
            github_publish, name,
            lambda *_a, _name=name, **kwargs: calls.append(
                (_name, kwargs.get("expected_head_sha"))
            ) or {"full_name": "octocat/widgets"},
        )
    existing = kind == "existing"
    publish = PublishRequest(
        owner="octocat", name="widgets", user_login="octocat", token="FAKETOKEN",
        create_repository=not existing,
        repository_id=1 if existing else None,
        installation_id=2 if existing else None,
    )

    payload, outcome = run(
        clone.ClonePlan(outcome=clone.CLONE_OUTCOME_MAKE_IT_MINE, publish=publish)
    )

    tip = _git(root, "rev-parse", "feature")
    assert calls == [{
        "new": ("create_repo", None),
        "existing": ("verify_existing_repo", tip),
        "resumed": ("verify_resumable_repo", tip),
    }[kind]]
    assert payload["default_branch"] == outcome.branch == "feature"
    assert _git(mine, "rev-parse", "feature") == tip


def test_a_missing_existing_checkout_is_never_cloned(applied, tmp_path):
    run, root, _source = applied
    root.rename(tmp_path / "moved")

    with pytest.raises(onboard_project.OnboardProjectError, match="no longer the exact"):
        run(clone.ClonePlan(outcome=clone.CLONE_OUTCOME_SOURCE))

    assert not root.exists()


@pytest.mark.parametrize(
    "origin",
    [
        "/srv/origin.git", "../origin.git", r"C:\repos\origin.git",
        "C:/repos/origin.git", r"\\server\share\origin.git",
        "git@gitlab.com:acme/widgets.git", "ssh://git@gitlab.com:2222/acme/widgets.git",
    ],
)
def test_existing_origin_is_kept_for_apply_and_resume(origin):
    assert existing_checkout_origin(origin) == origin
    assert project_clone_resume.same_repo(safe_remote_url(origin), origin)


@pytest.mark.parametrize(
    "origin",
    [
        "", "http://gitlab.com/acme/widgets.git", "ext::sh -c anything",
        "ssh://git@gitlab.com/acme/widgets.git?token=hunter2",
        "ssh://git:hunter2@gitlab.com/acme/widgets.git",
        "git:hunter2@gitlab.com:acme/widgets.git",
        "git@gitlab.com:acme/widgets.git\nnext",
    ],
)
def test_unsafe_existing_origins_stay_refused(origin):
    with pytest.raises(ProjectOnboardError) as caught:
        existing_checkout_origin(origin)
    assert "hunter2" not in str(caught.value)
