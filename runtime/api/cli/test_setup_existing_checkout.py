"""Setup adopts an existing checkout's own origin and default branch."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from runtime.api.cli.setup_agent_test_support import (
    AgentDriver,
    git_checkout,
    isolate_agent_setup,
)
from runtime.api.cli.test_setup_agent_replay import walk_to_review
from yoke_cli.commands.adapters import onboard_apply
from yoke_cli.config import project_git_process

pytest.importorskip("textual")

NETWORK_COMMANDS = {"clone", "fetch", "ls-remote", "pull", "push"}
GITLAB_ORIGINS = (
    "git@gitlab.com:acme/widgets.git",
    "ssh://git@gitlab.com/acme/widgets.git",
)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _state(root: Path) -> dict[str, object]:
    return {
        "refs": _git(root, "for-each-ref"),
        "head": (root / ".git/HEAD").read_text(),
        "config": (root / ".git/config").read_bytes(),
        "index": _git(root, "ls-files", "--stage"),
        "files": sorted(p.name for p in root.iterdir()),
    }


@pytest.fixture
def setup(tmp_path: Path, monkeypatch, capsys):
    """Agent-mode Setup with the real Review preview and only Apply faked."""
    real = onboard_apply.apply_with_durable_report
    fake = isolate_agent_setup(tmp_path, monkeypatch)

    def apply(kwargs, tui_progress=None, **options):
        if not kwargs.get("apply"):
            return real(kwargs, tui_progress, **options)
        return fake(kwargs, tui_progress, **options)

    monkeypatch.setattr(onboard_apply, "apply_with_durable_report", apply)
    popen = subprocess.Popen

    def guarded(command, *args, **kwargs):
        if isinstance(command, (list, tuple)) and "git" in Path(str(command[0])).name:
            assert not NETWORK_COMMANDS & set(map(str, command)), command
        return popen(command, *args, **kwargs)

    checkout = git_checkout(tmp_path / "code" / "widgets")
    monkeypatch.setattr(project_git_process.subprocess, "Popen", guarded)
    return AgentDriver(capsys), fake, checkout


def _walk(drive: AgentDriver, checkout: Path, **answers: str) -> list[str]:
    return walk_to_review(
        drive,
        {
            "project.mode": "local-checkout",
            "project.folder": str(checkout),
            **{key.replace("__", "."): value for key, value in answers.items()},
        },
    )


@pytest.mark.parametrize("choice", ["source", "just-clone"])
@pytest.mark.parametrize("origin", ["local-path", *GITLAB_ORIGINS])
def test_setup_reviews_an_existing_origin_unchanged(setup, tmp_path, origin, choice):
    drive, fake, checkout = setup
    if origin == "local-path":
        origin = str(tmp_path / "origin.git")
    _git(checkout, "remote", "add", "origin", origin)
    before = _state(checkout)

    asked = _walk(drive, checkout, project__clone_outcome=choice)
    assert "project.clone_outcome" in asked
    code, lines = drive("review.confirm=apply")

    assert (code, lines[-1]["state"]) == (0, "done"), lines[-1]
    assert fake.applied[0]["project_remote_url"] == origin
    assert _state(checkout) == before


@pytest.mark.parametrize("origin", [False, True])
def test_setup_saves_main_from_a_feature_branch(setup, tmp_path, origin):
    drive, fake, checkout = setup
    if origin:
        ref = "refs/remotes/origin/main"
        _git(checkout, "remote", "add", "origin", str(tmp_path / "origin.git"))
        _git(checkout, "update-ref", ref, "HEAD")
        _git(checkout, "symbolic-ref", "refs/remotes/origin/HEAD", ref)
    _git(checkout, "switch", "-q", "-c", "feature")
    before = _state(checkout)

    _walk(drive, checkout, project__clone_outcome="source")
    drive("review.confirm=apply")

    assert fake.applied[0]["project_default_branch"] == "main"
    assert _state(checkout) == before


@pytest.mark.parametrize(
    "origin",
    [
        "https://user:hunter2@gitlab.com/acme/widgets.git",
        "ssh://git:hunter2@gitlab.com/acme/widgets.git",
        "ssh://git%3Ahunter2@gitlab.com/acme/widgets.git",
        "git:hunter2@gitlab.com:acme/widgets.git",
    ],
)
def test_setup_refuses_a_credentialed_origin_without_printing_it(setup, origin):
    drive, fake, checkout = setup
    _git(checkout, "remote", "add", "origin", origin)

    with pytest.raises(AssertionError) as caught:
        _walk(drive, checkout, project__clone_outcome="source")

    assert "credential-free" in str(caught.value)
    assert "hunter2" not in str(caught.value) + drive.stderr
    assert fake.applied == []
