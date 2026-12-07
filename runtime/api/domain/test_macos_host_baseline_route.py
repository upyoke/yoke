"""A macOS baseline installs the release its walker's control plane publishes."""

import pytest

from yoke_contracts.api_urls import (
    DISTRIBUTION_BASE_URL_ENV,
    DISTRIBUTION_PROD_URL,
    DISTRIBUTION_STAGE_URL,
    HOSTED_PROD_API_URL,
    HOSTED_STAGE_API_URL,
)
from yoke_contracts.machine_config import reader as machine_config
from yoke_core.domain.host_baseline_operations import run_host_baseline
from runtime.api.domain.machine_qa_test_support import FakeHostControl


def _connect(monkeypatch, api_url):
    monkeypatch.setattr(
        machine_config, "active_connection", lambda: {"api_url": api_url}
    )


@pytest.mark.parametrize(
    "api_url,origin",
    [
        (HOSTED_PROD_API_URL, DISTRIBUTION_PROD_URL),
        (HOSTED_STAGE_API_URL, DISTRIBUTION_STAGE_URL),
    ],
)
def test_shell_preconfigured_installs_the_connection_release(
    monkeypatch, api_url, origin
):
    _connect(monkeypatch, api_url)
    control = FakeHostControl()
    result = run_host_baseline(control, "shell-preconfigured")
    assert result.ok, result.evidence
    assert control.full_reset_calls == 1
    download, install, path_fix = control.shell_commands
    assert f"{origin}/install" in download
    assert f"{DISTRIBUTION_BASE_URL_ENV}={origin}" in install
    assert path_fix.endswith(" path fix --yes")
    assert not control.fixture_remotes
    assert result.evidence["setup_operations"] == [
        {"id": "installer.current-release-prepare", "outcome": "passed"},
        {"id": "machine.path-prepare", "outcome": "passed"},
    ]


def test_fresh_host_resets_without_installing(monkeypatch):
    _connect(monkeypatch, HOSTED_PROD_API_URL)
    control = FakeHostControl()
    result = run_host_baseline(control, "fresh-host")
    assert result.ok
    assert control.full_reset_calls == 1
    assert control.shell_commands == []
    assert not control.fixture_remotes


def test_unresolvable_distribution_names_its_cause(monkeypatch):
    def unreadable():
        raise machine_config.MachineConfigError("machine config is unreadable")

    monkeypatch.setattr(machine_config, "active_connection", unreadable)
    control = FakeHostControl()
    result = run_host_baseline(control, "shell-preconfigured")
    assert not result.ok
    assert result.error_code == "fixture_operation_failed"
    [operation] = result.evidence["setup_operations"]
    assert operation["id"] == "installer.current-release-prepare"
    assert "machine config is unreadable" in operation["reason"]
    assert control.shell_commands == []


def test_failed_reset_stops_before_install(monkeypatch):
    _connect(monkeypatch, HOSTED_PROD_API_URL)
    control = FakeHostControl(refuse_full_reset=True)
    result = run_host_baseline(control, "shell-preconfigured")
    assert not result.ok
    assert result.error_code == "test_mac_reset_failed"
    assert result.evidence["case_started"] is False
    assert control.shell_commands == []
