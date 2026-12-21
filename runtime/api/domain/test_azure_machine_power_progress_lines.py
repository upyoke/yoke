"""Routine Azure power lines name the Test Machine, never its resource ids.

A resource id carries the subscription id; only recovery commands print it.
"""

from __future__ import annotations

import pytest

from yoke_contracts.azure_admin import AzureAdminError
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain import azure_instance_power
from yoke_core.domain import cloud_machine_power as power
from yoke_core.domain.azure_instance_power import AzureMachinePower
from yoke_core.domain.deploy_remote import CommandResult
from runtime.api.domain.cloud_machine_power_test_support import TimingRunner, timed_out
from runtime.api.domain.test_azure_machine_power import (
    ID,
    IP_ID,
    OK,
    SETTINGS,
    controller as controller,
    data,
    details,
    nic,
)


pytestmark = pytest.mark.windows


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(azure_instance_power.time, "sleep", lambda _: None)


def _assert_names_machine_only(lines):
    assert lines
    for line in lines:
        assert "/subscriptions/" not in line, line
    assert any("azure-lab" in line for line in lines)


def test_power_state_read_and_start_lines_name_the_machine(controller):
    runner, lines = TimingRunner([details("VM deallocated"), nic(), OK, OK, OK, details()]), []
    power.power_on("project", SETTINGS, runner=runner, emit=lines.append)
    _assert_names_machine_only(lines)
    assert "  Azure VM azure-lab is VM deallocated" in lines
    assert "  attached Azure public IP to azure-lab" in lines
    assert any("Azure VM azure-lab start" in line for line in lines)
    assert any("Azure VM azure-lab to reach VM running" in line for line in lines)


def test_stop_and_public_ip_delete_lines_name_the_machine():
    runner = TimingRunner(
        [details(), OK, details("VM deallocated"), nic(True), OK, data([{"id": IP_ID}]), OK]
    )
    lines: list[str] = []
    AzureMachinePower(runner, ("az",), {}, ID, "project", lines.append, "azure-lab").stop()
    _assert_names_machine_only(lines)
    assert any("Azure VM azure-lab deallocate" in line for line in lines)
    assert "  deallocated Azure VM azure-lab" in lines
    assert "  deleted Azure public IP of azure-lab" in lines
    assert runner.calls[-1]["argv"][1:5] == ["network", "public-ip", "delete", "--ids"]


def test_timed_out_nic_read_retry_line_names_the_command_without_ids(controller):
    runner, lines = TimingRunner([details(), timed_out(), nic(True)]), []
    power.power_on("project", SETTINGS, runner=runner, emit=lines.append)
    (retry,) = [line for line in lines if "retrying" in line]
    assert "Azure network nic show timed out" in retry
    _assert_names_machine_only(lines)


def test_failed_network_call_names_the_command_without_ids():
    runner = TimingRunner(
        [details(), OK, details("VM deallocated"), nic(True), OK, data([{"id": IP_ID}]),
         CommandResult(1, "", "Denied")]
    )
    provider = AzureMachinePower(runner, ("az",), {}, ID, "project", lambda _: None, "azure-lab")
    with pytest.raises(AzureAdminError) as error:
        provider.stop()
    assert "Azure network public-ip delete failed: Denied" in str(error.value)
    assert "/subscriptions/" not in str(error.value)


def test_recoveries_still_print_runnable_commands_with_the_resource_id(controller):
    runner = TimingRunner([details("VM failed"), nic(True)])
    with pytest.raises(HostControlLocalError) as error:
        power.power_on("project", SETTINGS, runner=runner, emit=lambda _: None)
    read = f"yoke azure exec --project project -- vm show --ids {ID} --show-details"
    assert read in str(error.value) and read in error.value.recovery_hint
    assert power.stop_command("project", SETTINGS) == (
        f"yoke azure exec --project project -- vm deallocate --ids {ID}"
    )
