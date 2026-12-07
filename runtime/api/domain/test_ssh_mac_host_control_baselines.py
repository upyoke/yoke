"""The real SSH macOS control reaches baselines through the shared route."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_contracts.api_urls import (
    DISTRIBUTION_BASE_URL_ENV,
    DISTRIBUTION_PROD_URL,
    HOSTED_PROD_API_URL,
)
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.test_machine_types import HostActionResult
from yoke_core.domain.host_baseline_operations import run_host_baseline
from yoke_core.domain.host_control_runner import TestMachineMaterial
from yoke_core.domain.machine_qa_host_control import host_control_for
from yoke_core.domain.ssh_mac_host_control import SshMacHostControl
from yoke_core.domain.ssh_linux_host_control import SshLinuxHostControl
from yoke_core.domain.ssh_native_windows_host_control import (
    SshNativeWindowsHostControl,
)
from yoke_core.domain.ssh_windows_host_control import SshWindowsHostControl
from yoke_harness import ssh_host_baselines


@pytest.mark.parametrize(
    "control_class",
    [
        SshMacHostControl,
        SshLinuxHostControl,
        SshWindowsHostControl,
        SshNativeWindowsHostControl,
    ],
)
def test_every_host_control_reaches_baselines(control_class):
    assert callable(getattr(control_class, "reach_baseline", None))


@pytest.fixture
def mac_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    remote_commands: list[str] = []
    resets: list[str] = []

    def fake_run(argv, **kwargs):
        remote = str(argv[-1])
        if not remote_commands and not resets and "printf" not in remote:
            resets.append("facts")
            return SimpleNamespace(
                returncode=0, stdout="/Users/tester\n/bin/zsh\n\n", stderr=""
            )
        remote_commands.append(remote)
        stdout = "/Users/tester/.local/bin:/usr/bin" if "$PATH" in remote else ""
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def reset(control):
        resets.append("reset")
        return HostActionResult(True, {"baseline": "golden"})

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(ssh_host_baselines, "reach_user_equivalent_baseline", reset)
    monkeypatch.setattr(
        machine_config, "active_connection", lambda: {"api_url": HOSTED_PROD_API_URL}
    )
    key_path = tmp_path / "ssh_private_key"
    key_path.write_text("top-secret", encoding="utf-8")
    material = TestMachineMaterial(
        project_id=1,
        project="yoke",
        settings={
            "resource_name": "test-mac-studio",
            "host": "test-mac.local",
            "user": "yoke-test",
            "os": "macos",
            "operating_notes": "",
        },
        secrets={"ssh_private_key": "top-secret"},
        secret_paths={"ssh_private_key": str(key_path)},
    )
    control = host_control_for(material)
    assert isinstance(control, SshMacHostControl)
    return control, remote_commands, resets


def test_mac_shell_preconfigured_installs_production_release(mac_control):
    control, remote_commands, resets = mac_control
    result = run_host_baseline(control, "shell-preconfigured")
    assert result.ok, result.evidence
    assert resets == ["facts", "reset"]
    [download] = [c for c in remote_commands if c.startswith("/usr/bin/curl ")]
    assert f"{DISTRIBUTION_PROD_URL}/install" in download
    [install] = [c for c in remote_commands if DISTRIBUTION_BASE_URL_ENV in c]
    assert f"{DISTRIBUTION_BASE_URL_ENV}={DISTRIBUTION_PROD_URL}" in install
    assert any(c.endswith(" path fix --yes") for c in remote_commands)
    assert result.evidence["observed_present"] == {"login": True, "ssh": True}
    assert "top-secret" not in repr(remote_commands)


def test_mac_fresh_host_restores_without_installing(mac_control):
    control, remote_commands, resets = mac_control
    result = run_host_baseline(control, "fresh-host")
    assert result.ok
    assert resets == ["facts", "reset"]
    assert not any(c.startswith("/usr/bin/curl ") for c in remote_commands)
    assert not any(DISTRIBUTION_BASE_URL_ENV in c for c in remote_commands)
