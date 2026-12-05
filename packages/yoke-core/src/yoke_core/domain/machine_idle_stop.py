"""Stop a Yoke-started Test Machine under its exclusive host lease."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar

from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_core.domain.deploy_remote import CommandRunner
from yoke_core.domain.ec2_instance_power import Ec2InstancePowerError
from yoke_contracts.azure_admin import AzureAdminError
from yoke_contracts.azure_cli_prerequisite import AzureCliPrerequisiteError
from yoke_core.domain import cloud_machine_power as power
from yoke_core.domain.cloud_machine_ssh_readiness import emit_stderr

# Set while stop_released runs, so releasing its own hold does not re-enter it.
_stopping: ContextVar[bool] = ContextVar("cloud_machine_power_stopping", default=False)


def _stop_if_running(
    runner: CommandRunner,
    project: str,
    settings: Mapping[str, str],
    emit: Callable[[str], None],
) -> None:
    name = settings["resource_name"]
    try:
        with power.machine_power(project, settings, runner, emit) as provider:
            provider.stop()
            power._call("test_machine.power_stopped", {"test_machine": name})
    except (Ec2InstancePowerError, AzureAdminError, AzureCliPrerequisiteError) as exc:
        emit(
            compose_refusal(
                f"test_machine_power_stop_failed: idle Test Machine {name} may still be "
                f"allocated and billing: {exc}",
                recovery="fix the named cause; its next lease release retries, or stop it "
                f"now with `{power.stop_command(project, settings)}`",
            )
        )


def _hold_free_host(name: str) -> int | None:
    """Take the host's own lease if no one holds it; never join its line."""
    response = power._dispatch(
        "test_machine.lease_acquire", {"test_machine": name, "purpose": "idle-stop"}
    )
    if response.success:
        return int(response.result["claim_id"])
    error = response.error
    if error is not None and error.code in ("claim_held", "claim_stale_holder"):
        return None  # a new lease or a waiter's turn holds it: keep it running
    raise power._refused(
        "test_machine_power_hold_failed",
        f"Test Machine {name} could not be held for its stop "
        f"({error.code if error else 'unknown'}: {error.message if error else ''})",
        "run the Yoke CLI release that the server serves, or update the "
        "server; the machine's next lease release retries the stop",
    )


def stop_released(
    machines: list[Mapping[str, str]],
    *,
    runner: CommandRunner | None = None,
    emit: Callable[[str], None] = emit_stderr,
    actor=None,
    relay_env=None,
) -> None:
    """Stop cloud Test Machines a call's lease release left free.

    The response of any call whose release freed a cloud host names it, and
    the calling client runs this. The stop holds the host's own lease, so a
    concurrent acquirer queues behind it and then finds the host stopping;
    a host someone else holds keeps running. A failure is printed as a named
    refusal and never replaces the call's own result.
    """
    if _stopping.get():
        return  # releasing this stop's own hold names the host again
    token = _stopping.set(True)
    try:
        with power.power_dispatch_scope(actor=actor, relay_env=relay_env):
            for machine in machines:
                _stop_one(
                    str(machine["power_project"]), str(machine["test_machine"]), runner, emit
                )
    finally:
        _stopping.reset(token)


def _stop_one(
    project: str,
    name: str,
    runner: CommandRunner | None,
    emit: Callable[[str], None],
) -> None:
    try:
        claim_id = _hold_free_host(name)
        if claim_id is None:
            return
        try:
            detail = power._call("test_machine.get", {"test_machine": name})
            settings = detail["settings"]
            if (
                detail.get("yoke_started")
                and detail.get("power_project") == project
                and settings.get("cloud_instance_id")
            ):
                _stop_if_running(
                    runner or CommandRunner(),
                    project,
                    settings,
                    emit,
                )
        finally:
            power._call(
                "claims.coordination_claim.release",
                {"claim_id": claim_id, "reason": "cloud Test Machine stop settled"},
            )
    except HostControlLocalError as exc:
        emit(compose_refusal(f"{exc.code}: {exc}", recovery=exc.recovery_hint))
    except Exception as exc:  # noqa: BLE001 - a stop never masks its call
        emit(
            compose_refusal(
                f"test_machine_power_stop_failed: Test Machine {name} may still "
                f"be running ({type(exc).__name__}: {exc})",
                recovery=f"run `yoke test-machine verify "
                f"--test-machine {name}`, whose release stops it",
            )
        )


__all__ = ["stop_released"]
