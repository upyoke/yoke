"""Pure classifier + reader for ``items.test_results`` content.

Domain-layer single source of truth for the verdict the merge engine
substitutes when no required CI checks are configured. Also consumed by
``check_polishing_implementation_to_implemented_gate`` so the polish
phase refuses to advance a project's items with empty/failed verdicts —
the symmetric upstream half of the merge gate. The ``items.test_results``
reader lives here too so the polish gate (domain layer) and the merge
engine (orchestration layer) consume one source of truth without the
domain→orchestration import the architecture model forbids.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from yoke_core.domain import db_helpers


def _p(conn) -> str:
    from yoke_core.domain import db_backend

    return "%s" if db_backend.connection_is_postgres(conn) else "?"


_FAILURE_SIGNATURE = re.compile(r"\b(FAILED|ERROR|ERRORS)\b")
_PYTEST_PASS_VERDICT = re.compile(
    r"(?:=+\s*\d+\s+passed[^=]*=+)"
    r"|(?:^\s*\d+\s+passed(?:\s+in\s+[\d.]+s)?\s*$)",
    re.MULTILINE,
)

# Verdict head-SHA binding (freshness). Polish stamps the worktree HEAD
# SHA the verdict ran against into the captured blob as an HTML comment;
# the merge engine refuses a CI-substitute verdict whose stamp does not
# match the PR head SHA, closing the "stale local PASS sails through when
# CI is skipped" hole. The comment shape carries no FAILED / ERROR token
# and no pytest pass-verdict pattern, so it never perturbs
# ``classify_test_results``.
_VERDICT_SHA_MARKER = "yoke-verdict-head-sha"
_SHA_BODY = r"[0-9a-fA-F]{7,40}"
_VERDICT_SHA_RE = re.compile(
    r"<!--\s*" + _VERDICT_SHA_MARKER + r":\s*(" + _SHA_BODY + r")\s*-->"
)
_SHA_FULLMATCH = re.compile(r"^" + _SHA_BODY + r"$")


def classify_test_results(text: str) -> str:
    """Return ``"empty"`` | ``"failed"`` | ``"passed"`` for a captured pytest blob.

    ``"failed"`` when the text contains a pytest failure signature
    (``FAILED`` / ``ERROR`` / ``ERRORS`` on word boundaries — pytest
    emits these tokens uppercase). ``"passed"`` when a pytest PASS
    verdict appears with no failure tokens. Two pass-verdict shapes
    are first-class: the equals-banner pytest emits in normal mode
    (``=== N passed in TIMEs ===``) AND the line-anchored standalone
    verdict pytest emits in ``-q`` (quiet) mode (``N passed in TIMEs``
    on its own line, ``in TIMEs`` optional). Anything else — including
    prose summaries like ``all tests passed`` that lack a numeric
    verdict line — falls through to ``"empty"`` so callers refuse to
    substitute unclear evidence.
    """
    if not text or not text.strip():
        return "empty"
    if _FAILURE_SIGNATURE.search(text):
        return "failed"
    if _PYTEST_PASS_VERDICT.search(text):
        return "passed"
    return "empty"


def read_item_test_results(
    item_id: str | int,
    *,
    db_path: Optional[str] = None,
) -> str:
    """Read verdict evidence by public ref, or by a locally owned join key."""
    from yoke_contracts.public_ref import parse_public_item_ref
    from yoke_core.domain.control_plane_transport import local_connection_or_none

    text = str(item_id or "").strip()
    prefix, sequence = parse_public_item_ref(text)
    public_selector = prefix is not None and sequence is not None
    if not public_selector and (not text.isdigit() or int(text) <= 0):
        return ""
    conn: Any = local_connection_or_none(lambda: db_helpers.connect(db_path))
    if conn is None:
        from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
        call_dispatcher = get_structured_dispatch().call_dispatcher
        from yoke_core.domain.public_item_target import public_item_target

        response = call_dispatcher(
            function_id="items.get.run",
            target=public_item_target(item_id),
            payload={"fields": ["test_results"]},
        )
        if not response.success:
            message = response.error.message if response.error else "read refused"
            raise RuntimeError(f"test_results read failed: {message}")
        value = ((response.result or {}).get("fields") or {}).get("test_results")
        return value if isinstance(value, str) else ""
    try:
        if public_selector:
            from yoke_core.domain.item_ref_resolution import resolve_item_ref

            try:
                numeric_id = resolve_item_ref(conn, text)
            except ValueError:
                return ""
        else:
            numeric_id = int(text)
        row = conn.execute(
            f"SELECT test_results FROM items WHERE id={_p(conn)}", (numeric_id,)
        ).fetchone()
        value = row[0] if row else None
        return value if isinstance(value, str) else ""
    finally:
        conn.close()


def format_verdict_head_sha_trailer(head_sha: str) -> str:
    """Return the HTML-comment trailer binding a verdict to ``head_sha``.

    Single source of truth for the trailer shape so the polish writer and
    the merge-engine reader never drift. Returns ``""`` for an empty or
    non-sha input so callers never stamp a meaningless marker.
    """
    sha = (head_sha or "").strip()
    if not _SHA_FULLMATCH.match(sha):
        return ""
    return f"<!-- {_VERDICT_SHA_MARKER}: {sha} -->"


def extract_verdict_head_sha(text: str) -> Optional[str]:
    """Return the head SHA stamped into a verdict blob (lowercased), or ``None``.

    Reads the LAST occurrence so a re-stamped verdict (polish re-ran the
    suite after a fix) reports the most recent binding rather than a stale
    earlier one.
    """
    if not text:
        return None
    matches = _VERDICT_SHA_RE.findall(text)
    if not matches:
        return None
    return matches[-1].lower()


__all__ = [
    "classify_test_results",
    "read_item_test_results",
    "format_verdict_head_sha_trailer",
    "extract_verdict_head_sha",
]
