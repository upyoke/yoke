"""A source checkout's build identity for the install bundle."""

from __future__ import annotations

import subprocess

import pytest

from yoke_core.domain import install_bundle_project


def _committed_checkout(root):
    (root / "runtime/harness").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "yoke"\n')
    (root / "AGENTS.md").write_text("repo rules\n")
    (root / "runtime/harness/README.md").write_text("teaching\n")

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(root), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    git("add", ".")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-qm",
        "Initial source",
    )
    return git("rev-parse", "HEAD")


def test_proven_source_build_preserves_dirty_checkout_head(tmp_path) -> None:
    head = _committed_checkout(tmp_path)
    assert (
        install_bundle_project.proven_source_build(tmp_path, require_clean=True) == head
    )
    # Root AGENTS.md is not a shipped source; only shipped teaching gates.
    (tmp_path / "AGENTS.md").write_text("changed repo rules\n")
    assert (
        install_bundle_project.proven_source_build(tmp_path, require_clean=True) == head
    )
    rules = "runtime/harness/README.md"
    (tmp_path / rules).write_text("changed teaching\n")
    assert install_bundle_project.proven_source_build(tmp_path) == head
    with pytest.raises(install_bundle_project.CandidateIdentityError) as error:
        install_bundle_project.proven_source_build(tmp_path, require_clean=True)
    assert error.value.paths == (rules,)
    assert f"CANDIDATE_TREE_DIRTY {rules}" in str(error.value)
    assert "commit or discard" in str(error.value)


def test_proven_source_build_does_not_run_git_for_packaged_root(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("packaged roots must not spawn git")

    monkeypatch.setattr(install_bundle_project.subprocess, "run", unexpected)
    assert install_bundle_project.proven_source_build(tmp_path) == ""
    assert (
        install_bundle_project.proven_source_build(tmp_path, require_clean=True) == ""
    )


def test_proven_source_build_returns_empty_for_uncommitted_source(tmp_path):
    (tmp_path / "runtime/harness").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "yoke"\n')
    assert install_bundle_project.proven_source_build(tmp_path) == ""


@pytest.mark.parametrize(
    "resolved,exists", [("abc123", 0), ("A" * 40, 0), ("a" * 40, 1)]
)
def test_proven_source_build_requires_a_resolvable_full_commit(
    tmp_path,
    monkeypatch,
    resolved,
    exists,
):
    monkeypatch.setattr(
        install_bundle_project, "is_yoke_source_checkout", lambda root: True
    )

    def run(args, **kwargs):
        if args[3] == "rev-parse":
            return subprocess.CompletedProcess(args, 0, resolved + "\n", "")
        assert args[3:] == ["cat-file", "-e", f"{resolved}^{{commit}}"]
        return subprocess.CompletedProcess(args, exists, "", "")

    monkeypatch.setattr(install_bundle_project.subprocess, "run", run)
    assert install_bundle_project.proven_source_build(tmp_path) == ""
