"""An uninstalled registered checkout still has safe, explicit cleanup."""

import json
import subprocess

import pytest

from yoke_cli.config import writer
from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.project_install.uninstall import uninstall
from yoke_contracts.project_contract.install_error import ProjectInstallError


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def registered(tmp_path, monkeypatch):
    config = tmp_path / "machine/config.json"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(config.parent))
    writer.set_connection(
        "prod",
        transport="https",
        api_url="https://fixture.invalid",
        token="fixture",
        path=config,
    )
    root = tmp_path / "checkout"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.com")
    (root / "app.txt").write_text("owned source\n")
    git(root, "add", "app.txt")
    git(root, "commit", "-m", "Initial fixture")
    writer.register_project(root, 7, path=config)
    return root, config


def test_dirty_tree_removes_only_the_mapping_and_commits_nothing(registered):
    root, config = registered
    original = json.loads(config.read_text())
    before = git(root, "rev-parse", "HEAD")
    (root / "app.txt").write_text("operator edit\n")
    (root / "scratch.txt").write_text("untracked work\n")
    dirty = git(root, "status", "--porcelain")

    report = uninstall(root, config_path=config)

    assert report["outcome"] == "complete"
    assert report["files_removed"] == []
    assert "commit" not in report
    assert machine_config.project_id(root, config) is None
    expected = {**original, "connection_projects": {"prod": []}}
    assert json.loads(config.read_text()) == expected
    assert (root / "app.txt").read_text() == "operator edit\n"
    assert (root / "scratch.txt").read_text() == "untracked work\n"
    assert git(root, "rev-parse", "HEAD") == before
    assert git(root, "status", "--porcelain") == dirty


def test_missing_manifest_never_authorizes_deleting_unknown_installed_files(registered):
    root, config = registered
    (root / ".yoke").mkdir()
    (root / ".yoke/custom.txt").write_text("unowned\n")
    before = config.read_bytes()
    with pytest.raises(ProjectInstallError, match="project_uninstall_manifest_missing"):
        uninstall(root, config_path=config)
    assert config.read_bytes() == before
    assert (root / ".yoke/custom.txt").read_text() == "unowned\n"


def test_tracked_yoke_is_project_content_and_only_the_mapping_goes(registered):
    root, config = registered
    (root / ".yoke").mkdir()
    (root / ".yoke/custom.txt").write_text("unowned\n")
    git(root, "add", ".yoke/custom.txt")
    git(root, "commit", "-m", "Keep operator content")
    head = git(root, "rev-parse", "HEAD")
    report = uninstall(root, config_path=config)
    assert report["outcome"] == "complete"
    assert report["files_removed"] == []
    assert machine_config.project_id(root, config) is None
    assert (root / ".yoke/custom.txt").read_text() == "unowned\n"
    assert git(root, "rev-parse", "HEAD") == head
    assert not git(root, "status", "--porcelain")


def test_shared_connection_registration_is_preserved(registered):
    root, config = registered
    writer.set_connection(
        "other",
        transport="https",
        api_url="https://other.invalid",
        token="fixture",
        path=config,
    )
    writer.set_active_env("other", path=config)
    writer.register_project(root, 8, path=config)
    writer.set_active_env("prod", path=config)
    before = config.read_bytes()
    with pytest.raises(
        ProjectInstallError,
        match="project_uninstall_registration_project_identity_changed",
    ):
        uninstall(root, config_path=config)
    assert config.read_bytes() == before


def test_non_repo_removes_only_selected_registration_and_preserves_all_files(
    registered,
):
    root, config = registered
    (root / ".git").rename(root / "saved-git")
    (root / ".yoke").mkdir()
    (root / ".yoke/custom.txt").write_text("preserved layer\n")
    other = root.parent / "other"
    other.mkdir()
    writer.register_project(other, 9, path=config)
    writer.set_connection(
        "other",
        transport="https",
        api_url="https://other.invalid",
        token="fixture",
        path=config,
    )
    writer.set_active_env("other", path=config)
    writer.register_project(root, 8, path=config)
    writer.set_active_env("prod", path=config)
    original = json.loads(config.read_text())
    expected = json.loads(config.read_text())
    expected["connection_projects"]["prod"] = [
        row
        for row in original["connection_projects"]["prod"]
        if row["checkout"] != str(root)
    ]
    before_files = {
        str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()
    }

    report = uninstall(root, config_path=config)

    assert report["outcome"] == "complete"
    assert report["files_removed"] == []
    assert report["local_cleanup"]["trust"] == []
    assert config.read_bytes() == (json.dumps(expected, indent=2) + "\n").encode()
    assert {
        str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()
    } == before_files
