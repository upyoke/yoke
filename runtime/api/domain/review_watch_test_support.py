"""Shared world for review watch tests: an item waiting on one review request."""

from __future__ import annotations

import json
from typing import Any

from yoke_contracts.review_request import OPEN, ReviewRequest
from yoke_core.domain import item_merge_receipt_document as document
from runtime.api.domain.deployment_qa_stage_wake_delivery_test_support import (
    _claim,
    seed_session as seed_routable_session,
)
from runtime.api.fixtures.actor_roles import seed_org_role, seed_project_role
from yoke_core.domain.actor_permissions import ROLE_OWNER, seed_roles_and_permissions
from runtime.api.domain.steering_claim_test_support import (
    HUMAN_ACTOR_ID,
    PROJECT_ALPHA,
    seed_project,
)
from runtime.api.domain.test_steering_scope_membership import _seed_item

ITEM = 9301
HEAD = "a" * 40
NEXT_HEAD = "b" * 40
URL = "https://github.com/acme/app/pull/12"


def seed_world(conn: Any, *, provider: str = "gh", item_id: int = ITEM) -> None:
    seed_project(conn, PROJECT_ALPHA, "alpha")
    # The send-message role every seeded session's actor needs in the project.
    seed_roles_and_permissions(conn)
    seed_project_role(
        conn, actor_id=HUMAN_ACTOR_ID, project_id=PROJECT_ALPHA, role_name=ROLE_OWNER
    )
    row = conn.execute("SELECT org_id FROM projects WHERE id=%s", (PROJECT_ALPHA,)).fetchone()
    if row is not None and row[0] is not None:
        seed_org_role(conn, actor_id=HUMAN_ACTOR_ID, org_id=int(row[0]), role_name="viewer")
    conn.commit()
    seed_item(conn, item_id=item_id, provider=provider)


def seed_item(conn: Any, *, item_id: int, provider: str = "gh") -> None:
    _seed_item(conn, item_id)
    document.record_entry(
        conn,
        item_id=item_id,
        branch=f"ALPHA-{item_id}",
        target="main",
        commit_sha=HEAD,
        review_request={
            "provider": provider,
            "number": "12",
            "url": URL,
            "source": f"ALPHA-{item_id}",
            "target": "main",
            "submitted_sha": HEAD,
            "watcher_actor_id": str(HUMAN_ACTOR_ID),
        },
    )
    conn.commit()


def hold(
    conn: Any, session_id: str, item_id: int = ITEM, *, launch_origin: str = "operator"
) -> None:
    """Start ``session_id`` (person-opened unless launched) and give it the claim."""
    seed_routable_session(conn, session_id, PROJECT_ALPHA, launch_origin=launch_origin)
    _claim(
        conn,
        session_id=session_id,
        target_kind="item",
        scope_json=json.dumps({"item_id": item_id}),
    )


def end_session(conn: Any, session_id: str) -> None:
    conn.execute(
        "UPDATE harness_sessions SET ended_at=CURRENT_TIMESTAMP WHERE session_id=%s",
        (session_id,),
    )
    conn.execute(
        "UPDATE work_claims SET released_at=CURRENT_TIMESTAMP WHERE session_id=%s",
        (session_id,),
    )
    conn.commit()


def request(provider: str = "gh", **changes: Any) -> ReviewRequest:
    values: dict[str, Any] = {
        "provider": provider, "number": "12", "url": URL, "source": f"ALPHA-{ITEM}",
        "target": "main", "head_sha": HEAD, "state": OPEN, "review_rule": True,
        "review_required": True,
    }
    values.update(changes)
    return ReviewRequest(**values)


def recipients(conn: Any, item_id: int = ITEM) -> list[tuple[str, str]]:
    """``(session, body)`` for every review notice message sent for the item."""
    rows = conn.execute(
        "SELECT r.session_id, m.body FROM session_messages m JOIN "
        "session_message_recipients r ON r.message_id=m.message_id "
        "WHERE m.idempotency_key LIKE %s ORDER BY m.created_at, m.message_id",
        (f"review-notice:{item_id}:%",),
    ).fetchall()
    return [(str(row[0]), str(row[1])) for row in rows]


__all__ = [
    "HEAD", "ITEM", "NEXT_HEAD", "URL", "end_session", "hold", "recipients",
    "request", "seed_item", "seed_world",
]
