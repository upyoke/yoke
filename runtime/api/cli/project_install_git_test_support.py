"""Remote-backed checkout worlds for the install Git-boundary tests.

Proving install leaves Git alone needs a real remote: a bare repository, a
seeding clone that stands in for a teammate's machine, and the clone under
test. Everything is local paths, so no test touches the network.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from yoke_core.domain.project_install_test_helpers import make_bundle

OPERATOR_TEXT = "# Operator rules\n\nkeep this paragraph\n"

@dataclass(frozen=True)
class RemoteWorld:
    """A bare remote, a teammate's clone, and the checkout under test."""

    remote: Path
    teammate: Path
    checkout: Path

    def advance_remote(self, *, path: str, content: str, message: str) -> str:
        """Land a commit on the remote from the teammate's clone."""
        target = self.teammate / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        git(self.teammate, "add", "-A")
        git(self.teammate, "commit", "-q", "-m", message)
        git(self.teammate, "push", "-q", "origin", "main")
        return git(self.remote, "rev-parse", "main").stdout.strip()

    def remote_subjects(self) -> list[str]:
        listed = git(self.remote, "log", "--format=%s", "main").stdout
        return [line for line in listed.splitlines() if line.strip()]

    def remote_tip(self) -> str:
        return git(self.remote, "rev-parse", "main").stdout.strip()

    def remote_branches(self) -> list[str]:
        listed = git(self.remote, "for-each-ref", "--format=%(refname:short)")
        return [line.strip() for line in listed.stdout.splitlines() if line.strip()]

    def is_clean(self) -> bool:
        return not git(self.checkout, "status", "--porcelain").stdout.strip()


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def identify(root: Path) -> None:
    git(root, "config", "user.email", "install@test.invalid")
    git(root, "config", "user.name", "Install Test")


def remote_world(tmp_path: Path) -> RemoteWorld:
    """Build the bare remote, seed it, and clone the checkout under test."""
    remote = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(remote)],
        check=True,
    )
    teammate = tmp_path / "teammate"
    teammate.mkdir()
    git(teammate, "init", "-q", "-b", "main")
    identify(teammate)
    (teammate / "README.md").write_text("project\n", encoding="utf-8")
    (teammate / "AGENTS.md").write_text(OPERATOR_TEXT, encoding="utf-8")
    git(teammate, "add", "-A")
    git(teammate, "commit", "-q", "-m", "seed")
    git(teammate, "remote", "add", "origin", str(remote))
    git(teammate, "push", "-q", "-u", "origin", "main")
    checkout = tmp_path / "checkout"
    subprocess.run(
        ["git", "clone", "-q", str(remote), str(checkout)],
        check=True,
    )
    identify(checkout)
    return RemoteWorld(remote=remote, teammate=teammate, checkout=checkout)


def local_only_checkout(tmp_path: Path) -> Path:
    """A git checkout with no remote at all — an intentional outcome."""
    root = tmp_path / "local-only"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    identify(root)
    git(root, "config", "maintenance.auto", "false")
    git(root, "config", "gc.auto", "0")
    (root / "README.md").write_text("project\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "seed")
    return root


def bind_bundle(monkeypatch, bundle: dict | None = None) -> None:
    """Point the install runner at a fake bundle and skip machine registration."""
    from yoke_cli.project_install import runner
    from yoke_cli import project_repository_identity

    monkeypatch.setattr(project_repository_identity, "_binding_status", lambda *a, **k: None)
    monkeypatch.setattr(
        runner,
        "_resolve_bundle",
        lambda *_a, **_k: (bundle if bundle is not None else make_bundle(), "test"),
    )
    monkeypatch.setattr(
        runner,
        "_register_in_machine_config",
        lambda *_a, **_k: False,
    )


__all__ = [
    "OPERATOR_TEXT",
    "RemoteWorld",
    "bind_bundle",
    "git",
    "identify",
    "local_only_checkout",
    "remote_world",
]
