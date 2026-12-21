"""Start a leased cloud Test Machine with its declared power-project credentials."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal, Protocol

from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.azure_admin import AzureAdminError, ReadRetry, azure_session
from yoke_contracts.azure_cli_prerequisite import AzureCliPrerequisiteError
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain.cloud_machine_ssh_readiness import (
    emit_stderr,
    host_answers_ssh,
    wait_for_ssh_login,
)
from yoke_core.domain.deploy_remote import (
    DEFAULT_AWS_CAPABILITY_TYPE,
    CommandRunner,
    aws_machine_capability_env,
)
from yoke_core.domain.ec2_instance_power import (
    Ec2InstancePowerError,
)

# How the command running power_on came to hold its host lease: "held_before"
# (this session held it when the command started), "borrowed" (it runs under
# the session's live lease or walk lease) or "acquired" (this command took it).
LeaseOrigin = Literal["held_before", "borrowed", "acquired"]


def _refused(code: str, detail: str, recovery: str) -> HostControlLocalError:
    return HostControlLocalError(
        code=code, phase="power", detail=detail, recovery_hint=recovery
    )


_power_scope: ContextVar[dict[str, Any] | None] = ContextVar(
    "test_machine_power_dispatch_scope", default=None
)


@contextmanager
def power_dispatch_scope(*, actor=None, relay_env=None):
    """Use the releasing or acquiring call's identity and universe for power writes."""
    scope = {key: value for key, value in {"actor": actor, "relay_env": relay_env}.items() if value is not None}
    token = _power_scope.set(scope)
    try:
        yield
    finally:
        _power_scope.reset(token)


def _dispatch(function_id: str, payload: dict[str, Any]) -> Any:
    from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch

    build_actor = get_structured_dispatch().build_actor
    call_dispatcher = get_structured_dispatch().call_dispatcher

    options = dict(_power_scope.get() or {})
    if "actor" not in options:
        options["actor"] = build_actor()
    return call_dispatcher(
        function_id=function_id,
        target=TargetRef(kind="global"),
        payload=payload,
        **options,
    )


def _call(function_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = _dispatch(function_id, payload)
    if response.success:
        return dict(response.result or {})
    error = response.error
    raise _refused(
        "test_machine_power_read_failed",
        f"{function_id} refused ({error.code if error else 'unknown'}: "
        f"{error.message if error else 'no error'})",
        "fix the named cause and retry from the current Yoke CLI",
    )


def _aws_env(project: str) -> dict[str, str]:
    capability = _call(
        "projects.capability_settings.get",
        {"project": project, "cap_type": DEFAULT_AWS_CAPABILITY_TYPE},
    )
    settings = json.loads(str(capability.get("settings_json") or "{}"))
    region = str((settings or {}).get("region") or "").strip()
    try:
        if not region:
            raise RuntimeError("aws-admin capability settings declare no region")
        return aws_machine_capability_env(project, region)
    except RuntimeError as exc:
        raise _refused(
            "test_machine_power_aws_unavailable",
            f"project {project} cannot power its cloud Test Machines: {exc}",
            f"run `yoke aws admin-status --project {project}` and apply its "
            "remedy, then rerun",
        ) from exc


def registered_power_project(settings: Mapping[str, str]) -> str:
    """The project whose credentials power this cloud Test Machine, as registered now."""
    name = str(settings["resource_name"])
    detail = _call("test_machine.get", {"test_machine": name})
    project = detail.get("power_project")
    if not project or detail.get("settings", {}).get("cloud_instance_id") != settings.get("cloud_instance_id"):
        raise _refused(
            "test_machine_power_registration_changed",
            f"Test Machine {name} has no power project or its cloud instance changed",
            "read the current settings with yoke test-machine get and retry",
        )
    return str(project)


def power_on(
    project: str,
    settings: Mapping[str, str],
    *,
    runner: CommandRunner | None = None,
    emit: Callable[[str], None] = emit_stderr,
    lease_origin: LeaseOrigin = "acquired",
) -> None:
    """Start a cloud Test Machine for its lease; no-op without an instance id.

    A lease this command did not newly acquire kept the host from being
    stopped, so one answered SSH probe stands in for the cloud power read.
    Raises ``HostControlLocalError`` naming the failed step and its recovery.
    """
    instance_id = str(settings.get("cloud_instance_id") or "")
    if not instance_id:
        return
    name = str(settings["resource_name"])
    project = registered_power_project(settings)
    if lease_origin != "acquired" and host_answers_ssh(settings, runner):
        emit(f"  Test Machine {name} answers SSH under its {lease_origin} lease; no cloud power read")
        return
    read_command = (
        f"yoke {settings.get('cloud_provider', 'aws')} admin-status --project {project}"
    )
    try:
        with machine_power(
            project, settings, runner or CommandRunner(), emit
        ) as provider:
            read_command = provider.read_command
            prior = provider.start()
    except (Ec2InstancePowerError, AzureAdminError, AzureCliPrerequisiteError) as exc:
        raise _refused(
            "test_machine_power_start_failed",
            f"Test Machine {name}: {exc}",
            f"fix the named cause and rerun; inspect it with `{read_command}`",
        ) from exc
    if prior not in {"running", "pending", "VM starting"}:
        _call("test_machine.power_started", {"test_machine": name})
    if prior != "running":
        wait_for_ssh_login(project, settings, emit, runner=runner)
    return


class CloudMachinePower(Protocol):
    """Manage a leased VM and provide commands for operator recovery."""

    @property
    def read_command(self) -> str: ...

    @property
    def stop_command(self) -> str: ...

    def start(self) -> str: ...

    def stop(self) -> None: ...


def stop_command(project: str, settings: Mapping[str, str]) -> str:
    """The operator command that stops this cloud Test Machine by hand."""
    if settings.get("cloud_provider", "aws") == "azure":
        from yoke_core.domain.azure_instance_power import stop_command as azure_stop
        return azure_stop(project, settings["cloud_instance_id"])
    from yoke_core.domain.ec2_machine_power import stop_command as ec2_stop
    return ec2_stop(project, settings["cloud_instance_id"])


@contextmanager
def machine_power(
    project: str,
    settings: Mapping[str, str],
    runner: CommandRunner,
    emit: Callable[[str], None],
) -> Iterator[CloudMachinePower]:
    provider = settings.get("cloud_provider", "aws")
    instance_id = settings["cloud_instance_id"]
    if provider == "aws":
        from yoke_core.domain.ec2_machine_power import Ec2MachinePower

        yield Ec2MachinePower(runner, _aws_env(project), instance_id, project, emit)
    elif provider == "azure":
        from yoke_core.domain.azure_instance_power import AzureMachinePower

        capability = _call(
            "projects.capability_settings.get",
            {"project": project, "cap_type": "azure-admin"},
        )
        config = json.loads(str(capability.get("settings_json") or "{}"))
        subscription = str(config.get("subscription_id") or "")
        if not subscription or not instance_id.lower().startswith(
            f"/subscriptions/{subscription}/".lower()
        ):
            raise AzureAdminError(
                "VM resource id names a different subscription; correct azure-admin or the VM id and retry"
            )
        with azure_session(
            project, config, run=runner.run, retry=ReadRetry(emit=emit)
        ) as (command, env):
            yield AzureMachinePower(
                runner, command, env, instance_id, project, emit,
                str(settings["resource_name"]),
            )
    else:
        raise _refused(
            "test_machine_cloud_provider_unsupported",
            f"unknown provider {provider}",
            "set cloud_provider to aws or azure and retry",
        )


__all__ = [
    "LeaseOrigin",
    "machine_power",
    "power_on",
    "registered_power_project",
    "stop_command",
]
