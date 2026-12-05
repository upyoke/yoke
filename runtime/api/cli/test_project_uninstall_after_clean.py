"""Uninstall after ``git clean -fdX`` still removes everything install added.

The install record lives in the common Git directory, so cleaning ignored
files keeps it. A reinstall and an uninstall, from the main checkout or a
linked worktree, then restore ``.git/info/exclude`` byte for byte and leave
the project's tracked and untracked files alone, whether or not the prior
exclude file ended in a newline.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_cli.project_install.uninstall import uninstall
from yoke_contracts.project_contract.install_manifest import install_manifest_path
from yoke_contracts.testing.real_home_isolation import set_home
from yoke_core.domain.project_install_test_helpers import make_bundle

# The platform's own line ending: Windows teams write CRLF excludes.
NEWLINE = os.linesep.encode()
PRIOR_EXCLUDE = NEWLINE.join(
    [b"# team excludes", b"/build/", b"*.log", b"/scratch/notes.txt", b""]
)
# The same team file without its final newline.
OPEN_ENDED_EXCLUDE = PRIOR_EXCLUDE[: -len(NEWLINE)]
TEAM_FILE = "team/handbook.md"
TRACKED = ("README.md", "src/app.py")


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


def _common_dir(root: Path) -> Path:
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    return (common if common.is_absolute() else root / common).resolve()


@pytest.fixture(
    params=[PRIOR_EXCLUDE, OPEN_ENDED_EXCLUDE],
    ids=["ends with newline", "no trailing newline"],
)
def prior_exclude(request) -> bytes:
    return request.param


@pytest.fixture
def project(tmp_path, monkeypatch, prior_exclude):
    home = tmp_path / "home"
    home.mkdir()
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.com")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "maintenance.auto", "false")
    git(root, "config", "gc.auto", "0")
    for rel in TRACKED:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"tracked " + rel.encode() + NEWLINE)
    git(root, "add", "--", *TRACKED)
    git(root, "commit", "--no-verify", "-m", "Fixture project")
    team = root / TEAM_FILE
    team.parent.mkdir()
    team.write_bytes(b"# Team handbook" + NEWLINE)
    exclude = _common_dir(root) / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_bytes(prior_exclude)
    return root


def _project_bytes(root: Path) -> dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for rel in (*TRACKED, TEAM_FILE)}


def _install_clean_reinstall(root: Path, prior_exclude: bytes) -> None:
    apply_bundle(root, make_bundle(), source="test")
    assert (_common_dir(root) / "info" / "exclude").read_bytes() != prior_exclude
    git(root, "clean", "-fdX")
    record = install_manifest_path(root)
    assert record.is_file()
    assert record.is_relative_to(_common_dir(root))
    apply_bundle(root, make_bundle(), source="test")


@pytest.mark.parametrize("run_from", ["main checkout", "linked worktree"])
def test_uninstall_after_clean_restores_excludes(
    project, tmp_path, run_from, prior_exclude
):
    before = _project_bytes(project)
    head = git(project, "rev-parse", "HEAD")
    _install_clean_reinstall(project, prior_exclude)
    target = project
    if run_from == "linked worktree":
        target = tmp_path / "lane"
        git(project, "worktree", "add", "-b", "lane", str(target))
        # The linked worktree reads the one shared record.
        assert install_manifest_path(target) == install_manifest_path(project)

    report = uninstall(target)

    assert report["outcome"] == "complete", report
    assert report["manifest_removed"]
    exclude = _common_dir(project) / "info" / "exclude"
    assert exclude.read_bytes() == prior_exclude
    assert not install_manifest_path(project).exists()
    assert _project_bytes(project) == before
    assert git(project, "rev-parse", "HEAD") == head
    assert git(project, "status", "--porcelain", "--untracked-files=all") == (
        f"?? {TEAM_FILE}"
    )


def test_install_record_requires_a_checkout_root(project):
    with pytest.raises(Exception, match="install_record_requires_git_checkout"):
        install_manifest_path(project / "src")
