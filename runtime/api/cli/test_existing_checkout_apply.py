"""Apply keeps an existing checkout's origin and contents."""

from __future__ import annotations

import pytest

from runtime.api.cli.yoke_operations_cli_project_clone_outcome_test_support import (
    _clone_into,
    _git,
    _seed_bare_source,
)
from yoke_cli.config import (
    onboard_project,
    project_clone_resume,
    project_onboard,
    project_onboard_clone,
)
from yoke_cli.config import project_clone_support as clone
from yoke_cli.config.onboard_apply_report_metadata import safe_remote_url
from yoke_cli.config.project_git_remote_url import existing_checkout_origin
from yoke_cli.config.project_onboard_support import ProjectOnboardError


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

    run(clone.ClonePlan(outcome=choice))

    assert (root / ".git/config").read_bytes() == config
    assert _git(root, "for-each-ref") == refs
    assert _git(root, "branch", "--show-current") == "feature"
    assert _git(root, "remote", "get-url", "origin") == str(source)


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
        "/srv/me@corp/origin.git", "C:/Users/me@corp/origin.git",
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
        "~u:x/hunter2@h:a/w.git",
        ".u:x/hunter2@h:a/w.git",
        "ssh://u:12/hunter2@h/a/w.git",
        "ssh://u:12/hunter2%2540h/a/w.git", "ssh://x:/hunter2@h/a/w.git",
        "ssh://hunter2/x@h/a/w.git", r"DOMAIN\user:hunter2@h:a/w.git",
        "u/x:hunter2@h:a/w.git", "~u/x:hunter2@h:a/w.git",
        "~u/hunter2@h:a/w.git", "./u:hunter2@h:a/w.git",
    ],
)
def test_unsafe_existing_origins_stay_refused(origin):
    with pytest.raises(ProjectOnboardError) as caught:
        existing_checkout_origin(origin)
    assert "hunter2" not in str(caught.value)
