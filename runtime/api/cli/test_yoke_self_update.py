"""Tests for the client-local `yoke update` command."""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_cli.commands.adapters import self_update as command
from yoke_cli.config import distribution_write, self_update
from yoke_cli.self_host import release_target
from yoke_contracts.install_binding import KIND_PACKAGED_WHEEL, KIND_SOURCE_CHECKOUT
from yoke_contracts.server_image import pinned_server_image


@pytest.fixture(autouse=True)
def recorded_distribution(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("YOKE_MACHINE_CONFIG_FILE", str(tmp_path / "config.json"))
    distribution_write.save(origin="https://distribution.example", channel="stable")


def _completed(command_, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(command_, returncode, stdout, stderr)


def _binding(kind: str, version: str, checkout_root: str | None = None) -> dict:
    return {
        "kind": kind,
        "checkout_root": checkout_root,
        "module_origin": "/wherever/yoke_cli/__init__.py",
        "version": version,
    }


def _target(version: str, channel: str = "stable") -> release_target.ReleaseTarget:
    source_commit = "3" * 40
    return release_target.ReleaseTarget(
        version=version,
        source_commit=source_commit,
        image=pinned_server_image(version),
        base_url="https://distribution.example",
        channel=channel,
        installer_url="https://distribution.example/dist/install.py",
    )


def test_source_checkout_refuses_without_touching_anything(monkeypatch):
    monkeypatch.setattr(
        self_update.install_binding,
        "detect",
        lambda: _binding(KIND_SOURCE_CHECKOUT, "", "/work/yoke"),
    )
    monkeypatch.setattr(
        self_update.release_target,
        "channel_release_target",
        lambda **_kwargs: pytest.fail(
            "must not resolve a channel for a source checkout"
        ),
    )

    with pytest.raises(self_update.SelfUpdateError) as raised:
        self_update.run_update()

    assert "/work/yoke" in str(raised.value)
    assert "source checkout" in str(raised.value)


def test_already_current_skips_reinstall(monkeypatch):
    monkeypatch.setattr(
        self_update.install_binding,
        "detect",
        lambda: _binding(KIND_PACKAGED_WHEEL, "0.2.0.202610140434"),
    )
    monkeypatch.setattr(
        self_update.shutil, "which", lambda _name: "/usr/local/bin/yoke"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "channel_release_target",
        lambda **_kwargs: _target("0.2.0.202610140434"),
    )
    monkeypatch.setattr(
        self_update.release_target,
        "run_installer",
        lambda *_a, **_k: pytest.fail("already-current update must not reinstall"),
    )
    result = self_update.run_update()

    assert result == {
        "old_version": "0.2.0.202610140434",
        "new_version": "0.2.0.202610140434",
        "already_current": True,
        "direction": "none",
        "pinned": False,
        "channel": "stable",
        "channel_version": "0.2.0.202610140434",
        "base_url": "https://distribution.example",
        "project_refresh": {"status": "not_installed"},
        "relay_services": [],
    }


def _stub_version_change(monkeypatch) -> None:
    monkeypatch.setattr(
        self_update.install_binding,
        "detect",
        lambda: _binding(KIND_PACKAGED_WHEEL, "0.2.0.202610140433"),
    )
    monkeypatch.setattr(
        self_update.shutil, "which", lambda _name: "/usr/local/bin/yoke"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "channel_release_target",
        lambda **_kwargs: _target("0.2.0.202610140434"),
    )
    monkeypatch.setattr(
        self_update.release_target, "fetch_installer", lambda _target: b"installer"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "run_installer",
        lambda _target, _bytes, **_kwargs: _completed(("installer",)),
    )


def test_version_change_reinstall_only_probes_the_new_version(monkeypatch):
    """A successful reinstall runs nothing after the installer but the version
    probe, and its result names no credential-helper repair."""
    _stub_version_change(monkeypatch)
    calls = []

    def run(command, **_kwargs):
        calls.append(tuple(command))
        return _completed(command, stdout="0.2.0.202610140434\n")

    monkeypatch.setattr(self_update, "_RUN", run)

    result = self_update.run_update()

    assert calls == [("/usr/local/bin/yoke", "--version")]
    assert result["old_version"] == "0.2.0.202610140433"
    assert result["new_version"] == "0.2.0.202610140434"
    assert result["already_current"] is False
    assert not any(key.startswith("credential_helper") for key in result)


def test_stale_version_after_successful_installer_run_raises(monkeypatch):
    monkeypatch.setattr(
        self_update.install_binding,
        "detect",
        lambda: _binding(KIND_PACKAGED_WHEEL, "0.2.0.202610140433"),
    )
    monkeypatch.setattr(
        self_update.shutil, "which", lambda _name: "/usr/local/bin/yoke"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "channel_release_target",
        lambda **_kwargs: _target("0.2.0.202610140434"),
    )
    monkeypatch.setattr(
        self_update.release_target, "fetch_installer", lambda _target: b"installer"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "run_installer",
        lambda *_a, **_k: _completed(("installer",)),
    )
    # The installer reported success, but the freshly resolved `yoke` binary
    # still reports the OLD version -- a silent installer no-op/failure this
    # must not mistake for "already current" (that branch never reinstalls).
    monkeypatch.setattr(
        self_update,
        "_RUN",
        lambda command, **_k: _completed(command, stdout="0.2.0.202610140433\n"),
    )

    with pytest.raises(self_update.SelfUpdateError) as raised:
        self_update.run_update()

    assert "0.2.0.202610140433" in str(raised.value)
    assert "0.2.0.202610140434" in str(raised.value)


def test_installer_failure_raises_with_diagnostic(monkeypatch):
    monkeypatch.setattr(
        self_update.install_binding,
        "detect",
        lambda: _binding(KIND_PACKAGED_WHEEL, "0.2.0.202610140433"),
    )
    monkeypatch.setattr(
        self_update.shutil, "which", lambda _name: "/usr/local/bin/yoke"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "channel_release_target",
        lambda **_kwargs: _target("0.2.0.202610140434"),
    )
    monkeypatch.setattr(
        self_update.release_target, "fetch_installer", lambda _target: b"installer"
    )
    monkeypatch.setattr(
        self_update.release_target,
        "run_installer",
        lambda *_a, **_k: _completed(
            ("installer",), returncode=1, stderr="index unreachable"
        ),
    )

    with pytest.raises(self_update.SelfUpdateError) as raised:
        self_update.run_update()

    assert "index unreachable" in str(raised.value)


def test_command_error_path_prints_json_and_fails(monkeypatch, capsys):
    monkeypatch.setattr(
        command.self_update,
        "run_update",
        lambda **_kwargs: (_ for _ in ()).throw(
            self_update.SelfUpdateError("distribution unreachable")
        ),
    )

    assert command.update(["--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"ok": False, "error": "distribution unreachable"}
