"""Function-call dispatcher transport selection for the Yoke CLI."""

from __future__ import annotations

from yoke_contracts.field_note_text import DENIAL_FOOTER
from yoke_cli.transport.settled_response import settle_response as _settle_response
import importlib
import os
from pathlib import Path
import uuid
from typing import Any, Callable, Dict, Optional

from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.transport import function_version_skew
from yoke_cli.transport import https as https_transport
from yoke_cli.transport import local_github_dispatch
from yoke_cli.transport import self_deploy_relay
from yoke_cli.transport.installed_cli_staleness import (
    warn_if_behind_active_connection,
)
from yoke_cli.transport.public_ref_display import emit_response
from yoke_contracts.api.function_call import (
    ActorContext,
    FunctionCallRequest,
    FunctionCallResponse,
    FunctionError,
    TargetRef,
)
from yoke_contracts import direct_database_access, qa_evidence_plane
from yoke_contracts.control_plane_locality import local_authority_exempt
from yoke_contracts.machine_config import setup_status
from yoke_contracts.session_identity import (
    ANCHORS_DIR_NAME,
    CURSOR_SESSION_MAP_DIR_NAME,
    resolve_ambient_session_id,
)

LocalDispatch = Callable[[FunctionCallRequest], FunctionCallResponse]
HintResolver = Callable[[str], str]


def build_actor(
    *,
    actor_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> ActorContext:
    resolved_session = session_id or _resolve_session_id() or ""
    resolved_actor = actor_id or os.environ.get("YOKE_ACTOR_ID") or None
    return ActorContext(actor_id=resolved_actor, session_id=resolved_session)


_label_overrides_loaded = False
_label_overrides_value: Dict[str, str] = {}


def _client_label_overrides() -> Dict[str, str]:
    """The project's label-color override delta, resolved once per process.

    The client has the checkout, so it reads ``.yoke/labels`` and ships the
    delta in the request envelope; the server applies it without touching a
    file. Empty (the common case — a project that does not override) attaches
    nothing.
    """
    global _label_overrides_loaded, _label_overrides_value
    if not _label_overrides_loaded:
        try:
            from yoke_cli.config.checkout_context import resolve_repo_root_from_cwd
            from yoke_contracts.project_contract.label_policy import (
                overrides_delta,
                read_labels_file,
            )

            root = resolve_repo_root_from_cwd()
            labels = Path(root) / ".yoke" / "labels" if root else None
            _label_overrides_value = (
                dict(overrides_delta(read_labels_file(labels))) if labels else {}
            )
        except Exception:
            _label_overrides_value = {}
        _label_overrides_loaded = True
    return _label_overrides_value


def build_request(
    *,
    function_id: str,
    target: TargetRef,
    payload: Optional[Dict[str, Any]] = None,
    options: Optional[Dict[str, Any]] = None,
    preconditions: Optional[Dict[str, Any]] = None,
    actor: Optional[ActorContext] = None,
    request_id: Optional[str] = None,
    intent: Optional[str] = None,
    version: str = "v1",
) -> FunctionCallRequest:
    opts = dict(options or {})
    overrides = _client_label_overrides()
    if overrides and "label_color_overrides" not in opts:
        opts["label_color_overrides"] = dict(overrides)
    return FunctionCallRequest(
        function=function_id,
        version=version,
        actor=actor or build_actor(),
        target=target,
        request_id=request_id or str(uuid.uuid4()),
        intent=intent,
        payload=dict(payload or {}),
        preconditions=dict(preconditions or {}),
        options=opts,
    )


def call_dispatcher(
    *,
    function_id: str,
    target: TargetRef,
    payload: Optional[Dict[str, Any]] = None,
    options: Optional[Dict[str, Any]] = None,
    preconditions: Optional[Dict[str, Any]] = None,
    actor: Optional[ActorContext] = None,
    request_id: Optional[str] = None,
    intent: Optional[str] = None,
    timeout_s: Optional[float] = None,
    max_attempts: Optional[int] = None,
    local_only: bool = False,
    relay_env: Optional[str] = None,
    relay_config_path: str | Path | None = None,
    _local_dispatch: Optional[LocalDispatch] = None,
    _function_hint: Optional[HintResolver] = None,
    sensitive_values: tuple[str, ...] = (),
) -> FunctionCallResponse:
    """Build a request envelope and route it via the active transport.

    HTTPS relays to the server; a non-HTTPS one, even if just switched to, runs here.
    *relay_env* selects an HTTPS connection, optionally in *relay_config_path*.
    A named env without HTTPS is refused. A ``*-db-admin``
    door refuses routine calls. Self-deploy sends to paired HTTPS first and
    keeps the door as fallback. Protected postgres is operator-only.
    """

    request = build_request(
        function_id=function_id,
        target=target,
        payload=payload,
        options=options,
        preconditions=preconditions,
        actor=actor,
        request_id=request_id,
        intent=intent,
    )
    from yoke_contracts.public_item_contract import public_item_request_error

    refused = public_item_request_error(request)
    if refused is not None:
        return _refusal(request, refused)
    if local_only:
        return _settle_response(
            _call_local(request, _local_dispatch, client_local=True),
            sensitive_values, actor=request.actor,
        )
    if relay_env is None:
        # Evidence belongs in the store of the build serving the universe,
        # which a database door is not (see yoke_contracts.qa_evidence_plane).
        try:
            relay_env = qa_evidence_plane.evidence_relay_env(function_id)
        except qa_evidence_plane.EvidencePlaneUnresolved as exc:
            return _settle_response(
                _error_response(request, exc.code, str(exc)), sensitive_values
            )

    def relay(https: Any, attempts: Optional[int] = max_attempts) -> Any:
        handshake = https_transport.ServerHandshake()
        timeout = {} if timeout_s is None else {"timeout_s": timeout_s}
        response = https_transport.relay_https(
            request, https, handshake=handshake, max_attempts=attempts, **timeout
        )
        engine_version = getattr(handshake, "engine_version", "") or ""
        warn_if_behind_active_connection(env=https.env, server_version=engine_version)
        return _apply_version_skew_gate(
            response, request, https, handshake, _function_hint
        )

    self_deploy_env = (
        "" if relay_env else direct_database_access.self_deploy_https_env(function_id)
    )
    if self_deploy_env:
        # One https attempt: the door, not a retry ladder, answers a down API.
        answer = self_deploy_relay.relay_or_door(
            request,
            self_deploy_env,
            lambda https: relay(https, 1),
            lambda: _call_local(request, _local_dispatch),
        )
        return _settle_response(answer, sensitive_values, actor=request.actor)
    try:
        if relay_config_path is not None:
            https = https_transport.resolve_https_connection(
                relay_config_path, explicit_env=relay_env
            )
        elif relay_env:
            https = https_transport.resolve_https_connection(explicit_env=relay_env)
        else:
            https = https_transport.resolve_https_connection()
    except https_transport.TransportError as exc:
        return _settle_response(
            _error_response(request, "https_transport_misconfigured", str(exc)),
            sensitive_values,
        )
    if https is None and relay_env:
        return _settle_response(
            _error_response(
                request,
                "relay_env_unavailable",
                f"env {relay_env!r} was named as the plane that must run "
                f"{request.function!r}, but it resolves to no https "
                "connection on this machine; configure it with "
                f"`yoke connection set {relay_env} --api-url ...` or check "
                "`yoke env list`",
            ),
            sensitive_values,
        )
    if https is not None:
        return _settle_response(relay(https), sensitive_values, actor=request.actor, relay_env=https.env)
    refused = direct_database_access.use_https_env_error(
        function_id
    ) or setup_status.not_set_up_error(machine_config.load_config(), os.environ)
    if refused:
        return _settle_response(_refusal(request, refused), sensitive_values, actor=request.actor)
    with local_authority_exempt():
        answer = _call_local(request, _local_dispatch)
    return _settle_response(answer, sensitive_values, actor=request.actor)


def response_to_dict(response: FunctionCallResponse) -> Dict[str, Any]:
    return response.model_dump(mode="json")


def _resolve_session_id() -> Optional[str]:
    """Resolve the caller's harness session via the canonical ambient chain.

    The remote server cannot inspect the caller's process tree, so on https
    the client MUST stamp the session here, through the same shared resolver
    the engine uses (an env-only copy denied every mutating call from a
    harness with no session env var).
    """
    try:
        home = machine_config.yoke_home()
        return resolve_ambient_session_id(
            home / ANCHORS_DIR_NAME,
            os.environ,
            cursor_map_dir=home / CURSOR_SESSION_MAP_DIR_NAME,
        )
    except Exception:  # never break dispatch on identity resolution
        return None


def _call_local(
    request: FunctionCallRequest,
    local_dispatch: Optional[LocalDispatch],
    client_local: bool = False,
) -> FunctionCallResponse:
    dispatch_module = None
    if local_dispatch is None:
        try:
            dispatch_module = importlib.import_module(
                "yoke_core.domain.yoke_function_dispatch"
            )
        except ImportError as exc:
            return _error_response(
                request,
                "local_postgres_core_unavailable",
                "the active connection dispatches in-process through the "
                f"yoke-core engine, which is not importable here: {exc}",
                recovery_hint=(
                    "A local universe dispatches in-process by design. "
                    "Repair the install so the yoke-core engine imports, "
                    "or switch to an HTTPS connection with "
                    "`yoke env use <env>`."
                ),
            )
        local_dispatch = getattr(
            dispatch_module, "dispatch_local" if client_local else "dispatch"
        )
    try:
        return local_github_dispatch.call_with_machine_github_authorization(
            request,
            local_dispatch,
            core_available=dispatch_module is not None,
        )
    except Exception as exc:  # noqa: BLE001 -- the HTTPS route answers the same way
        return _error_response(
            request,
            "handler_exception",
            f"function call {request.function!r} raised {type(exc).__name__}: {exc}",
            recovery_hint=(
                "The in-process engine failed outside its typed answers. Rerun "
                f"the command; if it repeats, report it. {DENIAL_FOOTER}"
            ),
        )


def _apply_version_skew_gate(
    response: FunctionCallResponse,
    request: FunctionCallRequest,
    connection: "https_transport.HttpsConnection",
    handshake: "https_transport.ServerHandshake",
    function_hint: Optional[HintResolver],
) -> FunctionCallResponse:
    """Retype a relayed skew answer; see ``function_version_skew.retype_skew``."""
    return function_version_skew.retype_skew(
        response,
        request,
        server_version=getattr(handshake, "engine_version", ""),
        env_name=getattr(connection, "env", ""),
        function_hint=function_hint,
    )


def _error_response(
    request: FunctionCallRequest,
    code: str,
    message: str,
    *,
    recovery_hint: str | None = None,
) -> FunctionCallResponse:
    return _refusal(
        request,
        FunctionError(code=code, message=message, recovery_hint=recovery_hint),
    )


def _refusal(
    request: FunctionCallRequest, error: FunctionError
) -> FunctionCallResponse:
    return FunctionCallResponse(
        success=False,
        function=request.function,
        version=request.version,
        request_id=request.request_id,
        error=error,
    )


__all__ = [
    "build_actor",
    "build_request",
    "call_dispatcher",
    "emit_response",
    "response_to_dict",
]
