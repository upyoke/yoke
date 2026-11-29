from __future__ import annotations

from runtime.api.cli.github_machine_credential_cleanup_test_support import (
    _base_config as _base_config,
    _config as _config,
    _github_entry as _github_entry,
)


import json
from pathlib import Path

import pytest

from yoke_cli.config import github_git_credential_store
from yoke_cli.config import github_machine_state
from yoke_cli.config import github_user_tokens
from yoke_cli.config import writer
from yoke_cli.config import writer_github


def _credential(path: Path, label: str) -> None:
    github_git_credential_store.write_credential_document(
        path,
        {
            "schema_version": 2,
            "refresh_token": f"refresh-{label}",
            "refresh_expires_at": "2099-12-09T17:00:00+00:00",
        },
    )


def test_cleanup_protects_crash_tombstone_still_referenced_by_config(
    tmp_path,
    monkeypatch,
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    live = home / "secrets" / f"github-app-user-{'a' * 32}.json"
    _credential(live, "live")
    config = home / "config.json"
    _config(config, live)
    tombstone = github_machine_state.quarantine_owned_credential(live)
    assert tombstone is not None

    removed, failed = github_machine_state.cleanup_quarantined_credentials(config)

    assert (removed, failed) == (0, 0)
    assert tombstone.is_file()
    assert not live.exists()


def test_cleanup_never_infers_live_credential_is_orphaned_from_one_config(
    tmp_path,
    monkeypatch,
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    current = home / "secrets" / f"github-app-user-{'a' * 32}.json"
    orphan = home / "secrets" / f"github-app-user-{'b' * 32}.json"
    _credential(current, "current")
    _credential(orphan, "orphan")
    config = home / "config.json"
    _config(config, current)

    removed, failed = github_machine_state.cleanup_quarantined_credentials(config)

    assert (removed, failed) == (0, 0)
    assert current.is_file()
    assert orphan.is_file()


def test_cleanup_for_one_config_preserves_another_configs_live_credential(
    tmp_path,
    monkeypatch,
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    first = home / "secrets" / f"github-app-user-{'a' * 32}.json"
    second = home / "secrets" / f"github-app-user-{'b' * 32}.json"
    _credential(first, "first")
    _credential(second, "second")
    first_config = tmp_path / "first-config.json"
    second_config = tmp_path / "second-config.json"
    _config(first_config, first)
    _config(second_config, second)

    github_machine_state.cleanup_quarantined_credentials(first_config)

    assert first.is_file()
    assert second.is_file()


def test_interruption_after_config_commit_leaves_recoverable_old_credential(
    tmp_path,
    monkeypatch,
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    config = home / "config.json"
    _base_config(config)
    old = home / "secrets" / f"github-app-user-{'d' * 32}.json"
    new = home / "secrets" / f"github-app-user-{'e' * 32}.json"
    for path, label in ((old, "old"), (new, "new")):
        github_user_tokens.store_initial_token(
            path,
            {
                "access_token": f"access-{label}",
                "expires_in": 28800,
                "refresh_token": f"refresh-{label}",
                "refresh_token_expires_in": 15552000,
            },
            device_flow_completed=True,
            config_path=config,
        )
    writer.set_github(
        _github_entry(old),
        expected_credential_ref="",
        path=config,
    )

    with monkeypatch.context() as patch:
        patch.setattr(
            writer_github,
            "_release_owned_credential",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
        )
        with pytest.raises(KeyboardInterrupt):
            writer.set_github(
                _github_entry(new),
                expected_credential_ref=str(old),
                path=config,
            )

    assert json.loads(config.read_text(encoding="utf-8"))["connection_github"]["local"]["authorization"][
        "refresh_credential_ref"
    ] == str(new)
    assert old.is_file() and new.is_file()
    removed, failed = github_machine_state.cleanup_quarantined_credentials(config)
    assert (removed, failed) == (1, 0)
    assert not old.exists()
    assert new.is_file()


def test_cleanup_fails_closed_when_machine_config_is_unreadable(
    tmp_path,
    monkeypatch,
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    orphan = home / "secrets" / f"github-app-user-{'b' * 32}.json"
    _credential(orphan, "orphan")
    config = home / "config.json"
    config.write_text("{not-json", encoding="utf-8")

    assert github_machine_state.cleanup_quarantined_credentials(config) == (0, 0)
    assert orphan.is_file()
