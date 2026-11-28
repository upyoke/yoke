"""Project uninstall commits nothing, and owns its own edits.

Removal deletes the ``.yoke/.gitignore`` that kept the manifest, strategy
views and other local views ignored. Uninstall must still leave HEAD and the
index alone and the strategy views out of Git. The install's own append to
``.yoke/project.config`` must not read as an operator edit at uninstall.
"""

import subprocess

import pytest

from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_cli.project_install.uninstall import uninstall
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_core.domain.project_install_test_helpers import (
    DEFAULT_CONTRACT_FILES,
    contract_entry,
    make_bundle,
    strategy_entry,
)

IGNORED = (".yoke/install-manifest.json", ".yoke/local-view.md")
GITIGNORE = "install-manifest.json\nstrategy/\nlocal-view.md\n"


def git(root, *args):
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _bundle():
    bundle = make_bundle(
        contract=[
            *DEFAULT_CONTRACT_FILES,
            contract_entry(".yoke/.gitignore", GITIGNORE),
            contract_entry(PROJECT_CONFIG_REL, "file_line_limit=350\n"),
        ],
        strategy=[strategy_entry("mission", "Our mission.\n")],
    )
    bundle["managed_markdown"] = {
        "blocks": {"doctrine": "# Yoke doctrine\n"},
        "targets": [{"path": "AGENTS.md", "block": "doctrine"}],
    }
    return bundle


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.com")
    (root / "app.txt").write_text("operator code\n")
    git(root, "add", "app.txt")
    git(root, "commit", "--no-verify", "-m", "Project")
    apply_bundle(root, _bundle(), source="test")
    (root / ".yoke/local-view.md").write_text("local view\n")
    return root


def _strategy_paths(root):
    return sorted(
        path.relative_to(root).as_posix() for path in (root / ".yoke/strategy").iterdir()
    )


def test_install_left_the_local_views_ignored(checkout):
    assert _strategy_paths(checkout)
    assert not git(checkout, "ls-files", "--", *IGNORED, ".yoke/strategy")
    assert not git(checkout, "status", "--porcelain")


def test_removal_commits_nothing_and_tracks_no_ignored_path(checkout):
    strategy = _strategy_paths(checkout)
    head = git(checkout, "rev-parse", "HEAD")
    index = git(checkout, "ls-files", "-s")
    report = uninstall(checkout)
    assert "commit" not in report
    assert git(checkout, "rev-parse", "HEAD") == head
    assert git(checkout, "ls-files", "-s") == index
    assert not (checkout / ".yoke/.gitignore").exists()
    assert not git(checkout, "ls-files", "--", *IGNORED, *strategy)


def test_created_views_go_and_an_edited_one_stays_untracked(checkout):
    strategy = _strategy_paths(checkout)
    edited, *untouched = strategy
    (checkout / edited).write_text("# my plan\n")
    report = uninstall(checkout)
    # Install recorded creating every view; only the untouched ones leave.
    assert report["strategy_files_removed"] == untouched
    assert report["strategy_files_preserved"] == [edited]
    assert _strategy_paths(checkout) == [edited]
    assert not git(checkout, "ls-files", "--", *strategy)
    assert not git(checkout, "ls-tree", "-r", "--name-only", "HEAD", ".yoke/strategy")


def test_check_previews_the_kept_strategy_views_the_real_run_names(checkout):
    edited = _strategy_paths(checkout)[0]
    (checkout / edited).write_text("# my plan\n")
    status = git(checkout, "status", "--porcelain", "--untracked-files=all")
    check = uninstall(checkout, check=True)
    # The check changes nothing and plans what the real run does.
    assert git(checkout, "status", "--porcelain", "--untracked-files=all") == status
    report = uninstall(checkout)
    assert check["strategy_files_removed"] == report["strategy_files_removed"]
    assert check["strategy_files_preserved"] == report["strategy_files_preserved"] == [edited]
    kept = [w for w in report["warnings"] if w.startswith("project_uninstall_strategy_views_kept")]
    assert check["warnings"] == kept and len(kept) == 1


def test_install_appended_project_config_is_removed_without_warning(checkout):
    assert "AGENTS.md" in (checkout / PROJECT_CONFIG_REL).read_text()
    report = uninstall(checkout)
    assert PROJECT_CONFIG_REL in report["contract_files_removed"]
    assert not (checkout / PROJECT_CONFIG_REL).exists()
    assert not [w for w in report["warnings"] if PROJECT_CONFIG_REL in w]


def test_operator_edited_project_config_is_preserved(checkout):
    config = checkout / PROJECT_CONFIG_REL
    config.write_text(config.read_text() + "file_line_limit=500\n")
    report = uninstall(checkout)
    assert report["contract_files_preserved_modified"] == [PROJECT_CONFIG_REL]
    assert config.read_text().endswith("file_line_limit=500\n")
