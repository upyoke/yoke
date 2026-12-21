"""Azure power survives one slow control-plane read and never resends a state change."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from yoke_contracts.azure_admin import POWER_READ_TIMEOUT_SECONDS, AzureAdminError
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain import azure_instance_power, machine_idle_stop
from yoke_core.domain import cloud_machine_power as power
from yoke_core.domain.azure_instance_power import AzureMachinePower
from runtime.api.domain.cloud_machine_power_test_support import TimingRunner, timed_out
from runtime.api.domain.test_azure_machine_power import (
    ID,
    SETTINGS,
    controller as controller,
    data,
    details,
    nic,
)


pytestmark = pytest.mark.windows


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(azure_instance_power.time, "sleep", sleeps.append)
    return sleeps


def _actions(runner):
    return [" ".join(call["argv"][1:3]) for call in runner.calls]


def _retry_lines(lines):
    return [line for line in lines if "retrying" in line]


@pytest.mark.parametrize(
    "script",
    [[timed_out(), details(), nic(True)], [details(), timed_out(), nic(True)]],
    ids=["vm-show", "nic-show"],
)
def test_running_vm_survives_one_timed_out_read(controller, no_backoff, script):
    runner, lines = TimingRunner(script), []
    power.power_on("project", SETTINGS, runner=runner, emit=lines.append)
    assert len(_retry_lines(lines)) == 1 and "Traceback" not in "".join(lines)
    assert len(runner.calls) == 3 and no_backoff == [10]
    assert {call["timeout"] for call in runner.calls} == {POWER_READ_TIMEOUT_SECONDS}


def test_read_that_keeps_timing_out_refuses_after_bounded_attempts(controller):
    runner, lines = TimingRunner([timed_out()] * 3), []
    with pytest.raises(HostControlLocalError) as error:
        power.power_on("project", SETTINGS, runner=runner, emit=lines.append)
    assert error.value.code == "test_machine_power_start_failed"
    assert "vm show" in str(error.value) and "3 attempts" in str(error.value)
    assert "azure exec" in error.value.recovery_hint
    assert len(runner.calls) == 3 and len(_retry_lines(lines)) == 2


def test_read_slower_than_the_old_cap_succeeds_first_time(controller):
    runner = TimingRunner([details(), nic(True)])
    power.power_on("project", SETTINGS, runner=runner, emit=lambda _: None)
    assert runner.calls[0]["timeout"] == POWER_READ_TIMEOUT_SECONDS > 80
    assert _actions(runner) == ["vm show", "network nic"]  # one vm show


def _provider(runner, lines):
    return AzureMachinePower(runner, ("az",), {}, ID, "project", lines.append, "azure-lab")


def test_timed_out_start_rereads_and_waits_without_resending():
    runner, lines = TimingRunner(
        [details("VM deallocated"), nic(True), timed_out(600), details("VM starting"), details()]
    ), []
    assert _provider(runner, lines).start() == "VM deallocated"
    assert _actions(runner) == ["vm show", "network nic", "vm start", "vm show", "vm show"]
    assert any("re-read the VM instead of sending it again" in line for line in lines)


def test_timed_out_start_that_never_landed_refuses_by_state():
    runner = TimingRunner([details("VM deallocated"), nic(True), timed_out(600), details("VM deallocated")])
    with pytest.raises(AzureAdminError, match="vm start timed out and the VM is VM deallocated.*azure exec"):
        _provider(runner, []).start()
    assert _actions(runner).count("vm start") == 1


def test_timed_out_deallocate_rereads_and_waits_without_resending():
    runner = TimingRunner(
        [details(), timed_out(600), details("VM deallocating"), details("VM deallocated"), nic(), data([])]
    )
    _provider(runner, []).stop()
    assert _actions(runner).count("vm deallocate") == 1
    assert _actions(runner)[:4] == ["vm show", "vm deallocate", "vm show", "vm show"]


@pytest.fixture
def idle_stop(monkeypatch):
    calls = []
    monkeypatch.setattr(power, "_call", lambda fn, payload: calls.append(fn) or {})

    def install(runner):
        @contextmanager
        def machine_power(project, settings, _runner, emit):
            yield AzureMachinePower(runner, ("az",), {}, ID, project, emit, "azure-lab")

        monkeypatch.setattr(power, "machine_power", machine_power)

    return calls, install


def test_release_stop_survives_one_timed_out_read(idle_stop):
    calls, install = idle_stop
    runner, lines = TimingRunner([timed_out(), details("VM deallocated"), nic(), data([])]), []
    install(runner)
    machine_idle_stop._stop_if_running(runner, "project", SETTINGS, lines.append)
    assert calls == ["test_machine.power_stopped"] and len(_retry_lines(lines)) == 1


def test_release_stop_that_keeps_timing_out_names_billing_and_deallocate(idle_stop):
    calls, install = idle_stop
    lines: list[str] = []
    install(TimingRunner([timed_out()] * 3))
    machine_idle_stop._stop_if_running(TimingRunner(), "project", SETTINGS, lines.append)
    assert calls == []
    refusal = lines[-1]
    assert "test_machine_power_stop_failed" in refusal and "may still be allocated and billing" in refusal
    assert f"yoke azure exec --project project -- vm deallocate --ids {ID}" in refusal
