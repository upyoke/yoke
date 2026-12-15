"""Register this machine at connect time and store its rotated credential.

Token-based connect registers on its saved destination before relay setup.
``yoke setup`` registers at the end of Apply. Status only reads registration;
registration is an explicit connect or reconnect action.

Registration rotates the machine-bound bearer and returns a refusal reason so
each caller can report the outcome and its own recovery.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from yoke_contracts.refusal_recovery import compose_refusal

REGISTER_TIMEOUT_S = 10.0
# One attempt, because the caller's own answer to a refusal is "report it and
# carry on". A control plane that can only be inventoried answers a function
# call 5xx, and the relay reads 5xx as a box worth waiting for: the full ladder
# then spends 94 seconds of backoff inside a connect-time command that had
# nothing to gain from any of them.
REGISTER_ATTEMPTS = 1
# The one command that registers a machine by hand, named by every surface
# that reports a refusal.
REGISTER_RECOVERY_COMMAND = "yoke machine register"


def register_this_machine(
    config_path: str | Path | None = None,
    *,
    environment: str | None = None,
) -> dict[str, Any]:
    """Register this host, returning what the registry now holds for it."""
    from yoke_contracts.machine_config.machine_name import machine_display_name
    from yoke_contracts.machine_config.runtime import machine_id as read_machine_id

    machine = read_machine_id(config_path)
    if not machine:
        return {
            "machine_id": None,
            "registered": False,
            "reason": "machine config has no canonical machine id",
        }
    payload = {"machine_id": machine, "name": machine_display_name()}
    try:
        response, retired = retry_if_retired(
            _call_register(payload, config_path=config_path, environment=environment),
            payload,
            config_path=config_path,
            environment=environment,
        )
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return {"machine_id": machine, "registered": False, "reason": str(exc)}
    if retired is not None:
        machine = read_machine_id(config_path)
    if not getattr(response, "success", False):
        return {
            "machine_id": machine,
            "registered": False,
            "reason": error_text(getattr(response, "error", None)),
        }
    result = getattr(response, "result", None) or {}
    record = result.get("machine") or {}
    persisted = _persist_credential(result, config_path, environment=environment)
    if persisted is not None:
        return {"machine_id": machine, "registered": False, "reason": persisted}
    return {
        "machine_id": machine,
        "registered": True,
        "name": record.get("name"),
        "owner_actor_id": record.get("owner_actor_id"),
        "access": record.get("access"),
        **({"retired_machine_id": retired} if retired is not None else {}),
    }


def retry_if_retired(
    response: Any,
    payload: Mapping[str, Any],
    *,
    config_path: str | Path | None = None,
    environment: str | None = None,
) -> tuple[Any, str | None]:
    """Register once more under a new machine id when the old one is retired.

    Returns the final response and the retired id it replaced, if any. The
    retired row and its history stay in the registry.
    """
    from yoke_contracts.machine_authorization import MACHINE_RETIRED

    from yoke_cli.config import machine_config_mutation

    error = getattr(response, "error", None)
    code = (
        error.get("code")
        if isinstance(error, Mapping)
        else getattr(error, "code", None)
    )
    if code != MACHINE_RETIRED:
        return response, None
    retired = str(payload["machine_id"])
    try:
        replacement = machine_config_mutation.replace_retired_machine_identity(
            retired, path=config_path
        )
    except machine_config_mutation.MachineConfigWriteError as exc:
        from yoke_contracts.api.function_call import FunctionError

        failure = FunctionError(
            code=MACHINE_RETIRED,
            message=compose_refusal(
                f"machine {retired} is retired and this computer's new machine identity could not be saved: {exc}.",
                recovery=f"repair ~/.yoke/config.json, then run `{REGISTER_RECOVERY_COMMAND}` again.",
            ),
        )
        return response.model_copy(update={"error": failure}), retired
    return _call_register(
        {**payload, "machine_id": replacement},
        config_path=config_path,
        environment=environment,
    ), retired


def _call_register(
    payload: Mapping[str, Any],
    *,
    config_path: str | Path | None,
    environment: str | None,
) -> Any:
    return _dispatch(
        "machine.register",
        payload,
        config_path=config_path,
        environment=environment,
    )


def _dispatch(
    function_id: str,
    payload: Mapping[str, Any],
    *,
    config_path: str | Path | None,
    environment: str | None,
) -> Any:
    """Send one registry call to *environment*, or to the active connection.

    A named https connection relays to its server. Any other named connection
    is a database this machine opens, so the call runs in-process against
    that connection whatever connection is active.
    """
    from yoke_contracts.api.function_call import TargetRef
    from yoke_contracts.machine_config import reader as machine_config
    from yoke_contracts.machine_config import schema as contract
    from yoke_contracts.machine_config.paths import select_read_config

    from yoke_cli.invocation_locality import routed_connection
    from yoke_cli.transport.dispatcher import call_dispatcher

    def call(**route: Any) -> Any:
        return call_dispatcher(
            function_id=function_id,
            target=TargetRef(kind="global"),
            payload=dict(payload),
            timeout_s=REGISTER_TIMEOUT_S,
            max_attempts=REGISTER_ATTEMPTS,
            **route,
        )

    if environment is None:
        return call()
    connection = machine_config.active_connection(config_path, explicit_env=environment)
    if str(connection.get("transport") or "") == contract.TRANSPORT_HTTPS:
        return call(relay_env=environment, relay_config_path=config_path)
    with select_read_config(config_path), routed_connection(environment):
        return call()


def show_this_machine(
    config_path: str | Path | None = None,
    *,
    environment: str | None = None,
) -> dict[str, Any]:
    """Read this host's durable registration without rotating credentials."""
    from yoke_contracts.machine_config.runtime import machine_id as read_machine_id

    machine = read_machine_id(config_path)
    if not machine:
        return {
            "machine_id": None,
            "registered": False,
            "reason": "machine config has no canonical machine id",
        }
    try:
        response = _dispatch(
            "machine.show",
            {"machine_id": machine},
            config_path=config_path,
            environment=environment,
        )
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return {"machine_id": machine, "registered": False, "reason": str(exc)}
    if not getattr(response, "success", False):
        error = getattr(response, "error", None)
        return {
            "machine_id": machine,
            "registered": False,
            "code": getattr(error, "code", None),
            "reason": error_text(error),
        }
    record = (getattr(response, "result", None) or {}).get("machine") or {}
    return {
        "machine_id": machine,
        "registered": True,
        "name": record.get("name"),
        "owner_actor_id": record.get("owner_actor_id"),
        "access": record.get("access"),
        "retired_at": record.get("retired_at"),
    }


def kept_record_notice(env: str, config_path: str | Path | None = None) -> str:
    """What removing connection *env* leaves of this machine's registry record.

    Asked of *env*'s registry before the connection goes, because afterwards
    this machine has no way to reach it.
    """
    import shlex

    outcome = show_this_machine(config_path, environment=env)
    machine = outcome.get("machine_id")
    quoted = shlex.quote(env)
    if outcome.get("registered"):
        return (
            f"{machine} stays registered on {quoted}; retire it with "
            f"`yoke --env {quoted} machine retire {machine} --confirm` "
            "from another machine connected to the same server. "
            "Use that machine's connection name."
        )
    if outcome.get("code") == "machine_unregistered":
        return (
            f"{machine} is not registered on {quoted}; no machine record stays there."
        )
    return (
        f"{machine or 'this machine'} may still be registered on {quoted}: its "
        f"registry could not be read before removal ({outcome.get('reason')}). "
        f"Check with `yoke --env {quoted} machine show {machine}` from another "
        "machine connected to the same server."
    )


def _persist_credential(
    result: Mapping[str, Any],
    config_path: str | Path | None,
    *,
    environment: str | None = None,
) -> str | None:
    """Store an HTTPS machine bearer, returning recovery text on failure."""
    from yoke_contracts.machine_config import schema as contract

    from yoke_contracts.machine_config import reader as machine_config
    from yoke_cli.config import writer

    connection = machine_config.active_connection(config_path, explicit_env=environment)
    if str(connection.get("transport") or "") != contract.TRANSPORT_HTTPS:
        return None
    credential = result.get("credential")
    token = credential.get("token") if isinstance(credential, Mapping) else None
    if not isinstance(token, str) or not token:
        return "machine_credential_unsupported: registration returned no bearer token"
    try:
        writer.set_credential(str(connection["env"]), token=token, path=config_path)
    except Exception as exc:  # noqa: BLE001 - actionable reconnect failure
        return f"machine_credential_store_failed: {exc}"
    return None


def error_text(error: Any) -> str:
    if isinstance(error, Mapping):
        return f"{error.get('code')}: {error.get('message')}"
    code = getattr(error, "code", None)
    message = getattr(error, "message", None)
    if code or message:
        return f"{code}: {message}"
    return "machine registration was refused"


__all__ = [
    "REGISTER_ATTEMPTS",
    "REGISTER_RECOVERY_COMMAND",
    "REGISTER_TIMEOUT_S",
    "error_text",
    "kept_record_notice",
    "register_this_machine",
    "retry_if_retired",
    "show_this_machine",
]
