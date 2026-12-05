"""Yoke function registry — frozen import-time handler catalog.

Each entry pairs a function id (``<family>.<subfamily>.<operation>``) with
its callable handler and Pydantic request/response models. Metadata fields
declare stability, owner, target kinds, side effects, emitted events,
guardrails, adapter status, and claim verification policy.

The registry is the single source of truth for which function ids exist.
The dispatcher rejects unknown ids; CLI adapters consume the registry to
discover schemas; doctor / lint surfaces consume the registry to detect
retired-adapter residue.

Public surface:

- :class:`RegistryEntry` — frozen dataclass per registered id.
- :class:`RegistryDuplicateError`, :class:`RegistryValidationError`.
- :func:`register` — import-time write.
- :func:`register_domain` — run one domain registrar once per registry.
- :func:`lookup`, :func:`list_entries`, :func:`schema_for`.
- :func:`require_floor_for_unserved_ids` — re-enable the new-id floor check.
- :func:`reset_registry_for_tests` — test-only reset hook.

The six values the dispatcher accepts for ``claim_required_kind`` are
``None``, ``"item"``, ``"epic"``, ``"qa_subject"``, ``"self_only"``,
``"steering"``.
Any other string raises :class:`RegistryValidationError` at import time.

The dispatcher emits ``YokeFunctionCalled`` for every call, so the
registry puts it first in every entry's ``emitted_event_names``.
Registrations declare only the events their handler emits.
"""

from __future__ import annotations

import importlib
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Type

from pydantic import BaseModel

from yoke_contracts.api.function_call import validate_function_id
from yoke_core.domain.function_serving_floor_ids import ALREADY_SERVED_FUNCTION_IDS


_STABILITY_VALUES = frozenset({"stable", "beta", "deprecated", "internal"})
# A function whose CLI adapter exists and is callable is "live"; a function
# reachable only through the dispatcher is "internal". Note this enum is NOT
# the operation-inventory vocabulary (wrapped / tool_cli / permanent / pending), which
# classifies the same has-an-adapter question on a different axis -- "wrapped"
# is not a value here and registering with it fails validation.
_ADAPTER_STATUS_VALUES = frozenset({"live", "deprecated", "retired", "internal"})
_CLAIM_REQUIRED_KIND_VALUES: Tuple[Optional[str], ...] = (
    None,
    "item",
    "epic",
    "qa_subject",
    "self_only",
    "steering",
)
# Emitted by the dispatcher for every call (yoke_function_dispatch_events).
DISPATCHER_EVENT_NAME = "YokeFunctionCalled"


class RegistryDuplicateError(Exception):
    """Raised when two handlers attempt to register the same function id."""


class RegistryValidationError(Exception):
    """Raised when a registration violates a static contract."""


@dataclass(frozen=True)
class RegistryEntry:
    """One frozen registry row keyed by ``function_id``."""

    function_id: str
    handler: Callable[..., Any]
    request_model: Type[BaseModel]
    response_model: Type[BaseModel]
    stability: str
    owner_module: str
    target_kinds: Tuple[str, ...]
    side_effects: Tuple[str, ...]
    emitted_event_names: Tuple[str, ...]
    guardrails: Tuple[str, ...]
    adapter_status: str
    version: str = "v1"
    replacement_function_id: Optional[str] = None
    removal_target_version: Optional[str] = None
    claim_required_kind: Optional[str] = None
    ambient_session_required: bool = True
    minimum_serving_version: Optional[str] = None


_REGISTRY: Dict[str, RegistryEntry] = {}
# Production import leaves this on so an id absent from the previous
# serving set cannot register without a floor. Test reset turns it off
# because fixtures reuse unfloored ids; require_floor_for_unserved_ids
# turns it back on for the floor contract tests.
_REQUIRE_UNSERVED_FLOOR = True
# Domain registrars already run against this registry. A caller that needs
# one domain (the hook orientation's setup-facts read) registers just that
# one; a later full registration still runs every other domain exactly once.
_REGISTERED_DOMAINS: set[str] = set()
_DOMAIN_LOCK = threading.RLock()


def register(
    function_id: str,
    handler: Callable[..., Any],
    request_model: Type[BaseModel],
    response_model: Type[BaseModel],
    *,
    stability: str,
    owner_module: str,
    target_kinds: List[str],
    side_effects: List[str],
    guardrails: List[str],
    adapter_status: str,
    emitted_event_names: Sequence[str] = (),
    version: str = "v1",
    replacement_function_id: Optional[str] = None,
    removal_target_version: Optional[str] = None,
    claim_required_kind: Optional[str] = None,
    ambient_session_required: bool = True,
    minimum_serving_version: Optional[str] = None,
) -> RegistryEntry:
    """Register a handler at import time.

    Raises :class:`RegistryDuplicateError` if ``function_id`` is already
    registered. Raises :class:`RegistryValidationError` for any static
    contract violation (bad id shape, unknown stability, deprecated
    without replacement, unknown claim-required kind, or an id absent
    from the previous serving set that omits ``minimum_serving_version``,
    or a hand declaration of the dispatcher's ``YokeFunctionCalled``).
    """
    if not validate_function_id(function_id):
        raise RegistryValidationError(
            f"function_id {function_id!r} does not match <family>.<subfamily>.<operation>"
        )
    if function_id in _REGISTRY:
        raise RegistryDuplicateError(
            f"function_id {function_id!r} is already registered"
        )
    if stability not in _STABILITY_VALUES:
        raise RegistryValidationError(
            f"unknown stability {stability!r}; expected one of {sorted(_STABILITY_VALUES)}"
        )
    if adapter_status not in _ADAPTER_STATUS_VALUES:
        raise RegistryValidationError(
            f"unknown adapter_status {adapter_status!r}; expected one of {sorted(_ADAPTER_STATUS_VALUES)}"
        )
    if stability == "deprecated" and not replacement_function_id:
        raise RegistryValidationError(
            f"deprecated function {function_id!r} requires replacement_function_id"
        )
    if claim_required_kind not in _CLAIM_REQUIRED_KIND_VALUES:
        accepted = sorted(repr(v) for v in _CLAIM_REQUIRED_KIND_VALUES)
        raise RegistryValidationError(
            f"unknown claim_required_kind {claim_required_kind!r}; "
            f"expected one of {accepted}"
        )
    if DISPATCHER_EVENT_NAME in emitted_event_names:
        raise RegistryValidationError(
            f"{function_id!r} declares {DISPATCHER_EVENT_NAME!r}; the registry "
            "adds it to every entry, so remove it from emitted_event_names"
        )
    floor = (minimum_serving_version or "").strip() or None
    if (
        _REQUIRE_UNSERVED_FLOOR
        and floor is None
        and function_id not in ALREADY_SERVED_FUNCTION_IDS
    ):
        raise RegistryValidationError(
            f"{function_id!r} is absent from the previous serving registry; "
            "declare minimum_serving_version ('next-release' until a release "
            "carries it)"
        )

    entry = RegistryEntry(
        function_id=function_id,
        handler=handler,
        request_model=request_model,
        response_model=response_model,
        stability=stability,
        owner_module=owner_module,
        target_kinds=tuple(target_kinds),
        side_effects=tuple(side_effects),
        emitted_event_names=(DISPATCHER_EVENT_NAME, *emitted_event_names),
        guardrails=tuple(guardrails),
        adapter_status=adapter_status,
        version=version,
        replacement_function_id=replacement_function_id,
        removal_target_version=removal_target_version,
        claim_required_kind=claim_required_kind,
        ambient_session_required=bool(ambient_session_required),
        minimum_serving_version=floor,
    )
    _REGISTRY[function_id] = entry
    return entry


def register_domain(registrar: Any) -> None:
    """Run *registrar*'s ``register`` against this registry once.

    *registrar* is a registrar module or its dotted name; a client that
    must not import engine modules itself passes the name.

    Concurrent first callers serialize here, so no caller sees a domain
    half-registered. A registrar that raises has the ids it already wrote
    removed and is not recorded, so a retry repeats its original failure
    instead of a duplicate-id error over a silently partial catalog.
    """
    if isinstance(registrar, str):
        registrar = importlib.import_module(registrar)
    key = registrar.__name__
    with _DOMAIN_LOCK:
        if key in _REGISTERED_DOMAINS:
            return
        before = set(_REGISTRY)
        try:
            registrar.register(sys.modules[__name__])
        except BaseException:
            for function_id in set(_REGISTRY) - before:
                del _REGISTRY[function_id]
            raise
        _REGISTERED_DOMAINS.add(key)


def registered_domains() -> frozenset[str]:
    """Names of the domain registrars that have run against this registry."""
    with _DOMAIN_LOCK:
        return frozenset(_REGISTERED_DOMAINS)


def lookup(function_id: str) -> Optional[RegistryEntry]:
    """Return the entry for ``function_id`` or ``None``."""
    return _REGISTRY.get(function_id)


def list_entries() -> List[RegistryEntry]:
    """Return all registered entries in insertion order."""
    return list(_REGISTRY.values())


def schema_for(function_id: str) -> Dict[str, Any]:
    """Return the JSON Schema for the entry's request payload.

    Raises ``KeyError`` if the id is not registered.
    """
    entry = _REGISTRY.get(function_id)
    if entry is None:
        raise KeyError(function_id)
    from yoke_contracts.public_item_contract import public_payload_schema

    return public_payload_schema(entry.request_model.model_json_schema())


def require_floor_for_unserved_ids() -> None:
    """Re-enable the new-id floor check after a test reset."""
    global _REQUIRE_UNSERVED_FLOOR
    _REQUIRE_UNSERVED_FLOOR = True


def reset_registry_for_tests() -> None:
    """Test-only reset hook. Real code should never call this."""
    global _REQUIRE_UNSERVED_FLOOR
    with _DOMAIN_LOCK:
        _REGISTRY.clear()
        _REGISTERED_DOMAINS.clear()
    _REQUIRE_UNSERVED_FLOOR = False


__all__ = [
    "DISPATCHER_EVENT_NAME",
    "RegistryEntry",
    "RegistryDuplicateError",
    "RegistryValidationError",
    "register",
    "register_domain",
    "registered_domains",
    "lookup",
    "list_entries",
    "schema_for",
    "require_floor_for_unserved_ids",
    "reset_registry_for_tests",
]
