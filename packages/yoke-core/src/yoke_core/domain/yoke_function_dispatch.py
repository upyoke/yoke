"""Dispatch registered functions with permission, claim and replay gates.

The response boundary renders internal item keys as project-qualified refs."""

from __future__ import annotations

from typing import Any, Optional, Tuple

from pydantic import ValidationError

from yoke_core.domain import machine_idle_notice as release_notice
from yoke_core.domain import yoke_function_dispatch_idempotency as idempotency_module
from yoke_core.domain.yoke_function_actor_identity import (
    bind_actor_identity,
)
from yoke_core.domain.yoke_function_dispatch_claims import verify_claim
from yoke_core.domain.yoke_function_dispatch_events import (
    emit_called,
    emit_downstream_degraded,
    emit_permission_denied,
    identity_event_context,
    serialize_payload,
)
from yoke_core.domain.yoke_function_dispatch_observability import (
    dispatch_observation,
    elapsed_duration_ms,
    note_handler_duration,
    start_duration_measurement,
)
from yoke_core.domain.yoke_function_dispatch_idempotency import (
    IdempotencyReplay,
    handle_idempotency,
)
from yoke_core.domain.yoke_function_dispatch_target import resolve_request_item_refs
from yoke_core.domain.function_connection_loss import name_connection_loss
from yoke_core.domain.function_lock_refusal import name_lock_refusal
from yoke_core.domain.function_read_deadline import invoke_handler
from yoke_core.domain.yoke_function_idempotency_scope import (
    authorization_scope_key,
    idempotency_payload_checksum,
)
from yoke_core.domain.pydantic_validation_safety import safe_validation_message
from yoke_core.domain.qa_request_subjects import request_subject_scope
from yoke_core.domain.session_missing_refusal import unregistered_session_refusal
from yoke_contracts.api.function_call import (
    FunctionCallRequest,
    FunctionCallResponse,
    FunctionError,
    HandlerOutcome,
)
from yoke_core.domain.yoke_function_permissions import dispatch_permission_for_request
from yoke_core.domain.yoke_function_registry import (
    RegistryEntry,
    list_entries,
    lookup,
)

_HANDLERS_REGISTERED = False


def _idempotency_lookup(request_id: str) -> Optional[IdempotencyReplay]:
    """Compatibility seam that forwards to the idempotency domain owner."""
    return idempotency_module._idempotency_lookup(request_id)


def _ensure_handlers_registered(function_id: str = "") -> None:
    """Register every handler before dispatch unless *function_id* is served.

    A registered *function_id* skips it, so a caller that registered only
    its domain keeps that narrow load; any other id registers the rest. A
    registry cleared by ``reset_registry_for_tests()`` re-arms registration.
    """
    global _HANDLERS_REGISTERED
    if (_HANDLERS_REGISTERED and list_entries()) or (function_id and lookup(function_id)):
        return
    from yoke_core.domain.handler_registry_runtime import (
        ensure_handlers_registered,
    )

    ensure_handlers_registered()
    _HANDLERS_REGISTERED = True


def _error_response(
    request: Optional[FunctionCallRequest],
    function_id: str,
    version: str,
    code: str,
    message: str,
    *,
    recovery_hint: Optional[str] = None,
    jsonpath: Optional[str] = None,
) -> FunctionCallResponse:
    return FunctionCallResponse(
        success=False,
        function=function_id,
        version=version,
        request_id=request.request_id if request is not None else None,
        result={},
        warnings=[],
        error=FunctionError(
            code=code,
            message=message,
            jsonpath=jsonpath,
            recovery_hint=recovery_hint,
        ),
        event_ids=[],
    )


def _coerce_request(
    request: Any,
) -> Tuple[Optional[FunctionCallRequest], Optional[FunctionCallResponse]]:
    """Return ``(typed_request, error_response)``; one is always None."""
    if isinstance(request, FunctionCallRequest):
        # Resolution adds engine join keys; never mutate the caller's envelope
        # or a target it will reuse for a subsequent public dispatch.
        return request.model_copy(deep=True), None
    try:
        typed = FunctionCallRequest.model_validate(request)
        return typed, None
    except ValidationError as exc:
        function_id = ""
        version = "v1"
        if isinstance(request, dict):
            function_id = str(request.get("function") or "")
            version = str(request.get("version") or "v1")
        return None, _error_response(
            None,
            function_id,
            version,
            "envelope_invalid",
            safe_validation_message(exc, prefix="envelope invalid"),
        )


def _build_response(
    entry: RegistryEntry,
    request: FunctionCallRequest,
    outcome: HandlerOutcome,
) -> FunctionCallResponse:
    return FunctionCallResponse(
        success=outcome.primary_success and outcome.error is None,
        function=entry.function_id,
        version=entry.version,
        request_id=request.request_id,
        result=dict(outcome.result_payload),
        warnings=list(outcome.warnings),
        error=outcome.error,
        event_ids=list(outcome.handler_event_ids),
    )


@request_subject_scope
def _dispatch_impl(
    request: Any,
    *,
    ambient_session_id: Optional[str] = None,
) -> FunctionCallResponse:
    """Route a function call envelope to its registered handler.

    Accepts either a :class:`FunctionCallRequest` or a plain dict (the
    dispatcher coerces dicts to the typed envelope so HTTP and in-process
    callers share one path).

    ``ambient_session_id`` overrides the ambient resolution (env chain,
    then the hook-written process-anchor registry) the actor-identity
    binding layer would otherwise perform. In-process Python callers
    typically leave this ``None`` so the local ambient chain resolves.
    HTTPS supplies the caller's session id and authenticated actor, so the
    server never consults its own ambient identity for that caller.
    """
    requested = request.get("function") if isinstance(request, dict) else None
    _ensure_handlers_registered(str(requested or getattr(request, "function", "")))
    typed_request, error = _coerce_request(request)
    if error is not None:
        return error
    assert typed_request is not None  # narrows for the type checker

    if isinstance(request, dict):
        from yoke_contracts.public_item_contract import public_item_request_error

        refused = public_item_request_error(typed_request)
        if refused is not None:
            return FunctionCallResponse(
                success=False,
                function=typed_request.function,
                version=typed_request.version,
                request_id=typed_request.request_id,
                error=refused,
            )

    entry = lookup(typed_request.function)
    if entry is None:
        from yoke_core.domain.retired_protocol_surfaces import unregistered_function_error
        return _error_response(
            typed_request,
            typed_request.function,
            typed_request.version,
            *unregistered_function_error(typed_request.function),
        )

    bound = bind_actor_identity(
        entry,
        typed_request,
        ambient_session_id=ambient_session_id,
    )
    if bound.error is not None:
        return bound.error
    assert bound.bound_request is not None  # narrows for the type checker
    typed_request = bound.bound_request
    unregistered = unregistered_session_refusal(entry, typed_request, bound)
    if unregistered is not None:
        return unregistered
    # Keep binder findings on every dispatcher event.
    identity_context = identity_event_context(bound) or None

    # Relay contract: clients carry raw item refs; the server resolves
    # them before permission / claim checks so both transports share one
    # resolution authority (yoke_function_dispatch_target).
    ref_error = resolve_request_item_refs(typed_request, entry.request_model)
    if ref_error is not None:
        return ref_error

    permission = dispatch_permission_for_request(entry, typed_request)
    if permission.error is not None:
        emit_permission_denied(
            typed_request,
            entry,
            permission_key=permission.permission_key,
            project=permission.project_slug,
            message=permission.error.error.message if permission.error.error else "",
            identity_context=identity_context,
        )
        return permission.error
    if permission.visible_project_ids is not None or permission.project_id is not None:
        options = dict(typed_request.options or {})
        if permission.visible_project_ids is not None:
            options["visible_project_ids"] = list(permission.visible_project_ids)
        if permission.project_id is not None:
            options["authorized_project_id"] = int(permission.project_id)
        typed_request = typed_request.model_copy(update={"options": options})

    payload_bytes, payload_hash = serialize_payload(typed_request.payload)
    idempotency_checksum = idempotency_payload_checksum(typed_request)
    authorization_scope = authorization_scope_key(
        permission_key=permission.permission_key,
        project_id=permission.project_id,
        project_slug=permission.project_slug,
        visible_project_ids=permission.visible_project_ids,
    )

    claim_verification: dict[str, Any] = {}
    with idempotency_module.request_reservation(entry, typed_request) as refused:
        if refused is not None:
            outcome = HandlerOutcome(primary_success=False, error=refused.error)
            handler_duration_ms = None
        else:
            idem = handle_idempotency(
                entry,
                typed_request,
                identity_context=identity_context,
                permission_key=permission.permission_key,
                project=permission.project_slug,
                authorization_scope=authorization_scope,
                payload_checksum=idempotency_checksum,
                lookup=_idempotency_lookup,
            )
            if idem is not None:
                return idem

            claim_error = verify_claim(
                entry,
                typed_request,
                evidence=claim_verification,
            )
            if claim_error is not None:
                return claim_error

            handler_started = start_duration_measurement()
            outcome = name_connection_loss(
                entry,
                typed_request,
                lambda e, r: name_lock_refusal(e, r, invoke_handler),
            )
            handler_duration_ms = elapsed_duration_ms(handler_started)
            note_handler_duration(handler_duration_ms)
            if not isinstance(outcome, HandlerOutcome):
                return _error_response(
                    typed_request,
                    entry.function_id,
                    entry.version,
                    "handler_contract",
                    f"handler for {entry.function_id!r} did not return HandlerOutcome",
                )

        response = _build_response(entry, typed_request, outcome)
        if response.warnings:
            emit_downstream_degraded(
                typed_request,
                entry,
                response.warnings,
                identity_context=identity_context,
                permission_key=permission.permission_key,
                project=permission.project_slug,
            )
        emit_called(
            typed_request,
            entry,
            outcome,
            response,
            payload_bytes,
            payload_hash,
            duration_ms=handler_duration_ms,
            identity_context=identity_context,
            permission_key=permission.permission_key,
            project=permission.project_slug,
            authorization_scope=authorization_scope,
            idempotency_payload_checksum=idempotency_checksum,
            claim_verification=claim_verification,
        )
        return response


def dispatch(
    request: Any,
    *,
    ambient_session_id: Optional[str] = None,
) -> FunctionCallResponse:
    with dispatch_observation(request) as mark_observed:
        with release_notice.collect_released_hosts() as hosts:
            response = _dispatch_impl(request, ambient_session_id=ambient_session_id)
        response = release_notice.released_hosts_response(response, hosts)
        from yoke_core.domain.function_response_refs import public_response

        response = public_response(response)
        mark_observed(response)
        return response


def dispatch_local(request: Any) -> FunctionCallResponse:
    """Dispatch from the caller's machine with client-local scope awareness."""
    from yoke_core.domain.yoke_function_dispatch_client_local import (
        dispatch_client_local,
    )

    return dispatch_client_local(request)


__all__ = ["dispatch", "dispatch_local"]
