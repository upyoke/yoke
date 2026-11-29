"""Registered read and write for an item's durable merge receipt document.

The merge boundary runs on the machine holding the checkout, and a control
plane reached over https has no local database there. These handlers put the
receipt write and read on the server side of that boundary so a merge records
its bookkeeping identically on a local Postgres universe and a relayed one.

The record and get pair are ``adapter_status='internal'`` merge glue rather
than an agent CLI surface, and claim-free for the same reason the done-transition finalize
writes are: the item claim and merge lock are enforced upstream by the merge
boundary itself, and a receipt that could be refused here would take crash
recovery down with it.

``merge_receipt.commits.attest`` is the operator surface beside them: the
repair a release names when an item's own commits reached its range without
the receipt recording them (:mod:`yoke_core.domain.item_merge_commit_attestation`).
"""

from __future__ import annotations

from typing import Any, List, Mapping, Optional

from pydantic import BaseModel, Field, ValidationError

from yoke_contracts.api.function_call import (
    FunctionCallRequest,
    FunctionError,
    HandlerOutcome,
)
from yoke_core.domain import item_merge_receipt_document as document
from yoke_core.domain.item_merge_commit_attestation import (
    CommitAttestationRefused,
    attest_commits,
)


class MergeFailure(BaseModel):
    label: str = ""
    phase: str = ""
    reason: str = ""


class RecordMergeReceiptRequest(BaseModel):
    branch: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)
    commit_sha: str = ""
    merge_sha: str = ""
    touched_files: List[str] = Field(default_factory=list)
    check_runs: List[dict] = Field(default_factory=list)
    contributed_commits: List[str] = Field(default_factory=list)
    failure: Optional[MergeFailure] = None
    settled: bool = False
    # The pull or merge request this identity was submitted to for review.
    review_request: Optional[dict] = None


class RecordMergeReceiptResponse(BaseModel):
    item_id: int
    entry: dict


class GetMergeReceiptRequest(BaseModel):
    branch: str = Field(..., min_length=1)
    # Lane retirement knows the branch but not the target it landed on.
    target: str = ""
    landed_only: bool = False


class GetMergeReceiptResponse(BaseModel):
    item_id: int
    found: bool
    entry: Optional[dict] = None


class AttestMergeReceiptCommitsRequest(BaseModel):
    commits: List[str] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)


class AttestMergeReceiptCommitsResponse(BaseModel):
    item_id: int
    branch: str
    target: str
    attested: List[str]
    already_recorded: List[str]


def _err(code: str, message: str) -> HandlerOutcome:
    return HandlerOutcome(
        primary_success=False,
        error=FunctionError(code=code, message=message),
    )


def _item_id(request: FunctionCallRequest) -> Optional[int]:
    if request.target.kind != "item" or request.target.item_id is None:
        return None
    return int(request.target.item_id)


def _connect_rw() -> Any:
    from yoke_core.domain import db_helpers

    return db_helpers.connect()


def _watched_by_caller(
    review_request: Optional[dict], request: FunctionCallRequest
) -> Optional[dict]:
    """Name the person whose sign-in opened the request: only their relay reads it.

    A ``gh`` or ``glab`` request can be read only with the developer's own
    sign-in, so the review watch hands it to that person's machine relay
    (:mod:`yoke_core.domain.review_watch`).
    """
    if not review_request:
        return review_request
    actor = str(request.actor.actor_id or "").strip()
    return {**review_request, "watcher_actor_id": actor} if actor else dict(review_request)


def handle_record_merge_receipt(request: FunctionCallRequest) -> HandlerOutcome:
    """Fold one merge's facts into the item's receipt document."""
    item_id = _item_id(request)
    if item_id is None:
        return _err(
            "target_invalid",
            "merge_receipt.record requires target.kind='item' and public_ref (PREFIX-N)",
        )
    try:
        body = RecordMergeReceiptRequest.model_validate(request.payload or {})
    except ValidationError as exc:
        return _err("payload_invalid", f"merge receipt payload invalid: {exc}")

    failure: Optional[Mapping[str, Any]] = None
    if body.failure is not None:
        failure = document.build_failure(
            label=body.failure.label,
            phase=body.failure.phase,
            reason=body.failure.reason,
        )
    try:
        with _connect_rw() as conn:
            entry = document.record_entry(
                conn,
                item_id=item_id,
                branch=body.branch,
                target=body.target,
                commit_sha=body.commit_sha,
                merge_sha=body.merge_sha,
                touched_files=body.touched_files,
                check_runs=body.check_runs,
                contributed_commits=body.contributed_commits,
                failure=failure,
                settled=body.settled,
                review_request=_watched_by_caller(body.review_request, request),
            )
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - surfaced as an advisory refusal
        return _err("merge_receipt_record_failed", str(exc))
    return HandlerOutcome(
        result_payload={"item_id": item_id, "entry": entry},
        primary_success=True,
    )


def handle_attest_merge_receipt_commits(
    request: FunctionCallRequest,
) -> HandlerOutcome:
    """Attest full commit SHAs to the item's newest landed receipt entry."""
    item_id = _item_id(request)
    if item_id is None:
        return _err(
            "target_invalid",
            "merge_receipt.commits.attest requires target.kind='item' and public_ref (PREFIX-N)",
        )
    try:
        body = AttestMergeReceiptCommitsRequest.model_validate(request.payload or {})
    except ValidationError as exc:
        return _err("payload_invalid", f"commit attestation payload invalid: {exc}")
    try:
        with _connect_rw() as conn:
            result = attest_commits(
                conn,
                item_id=item_id,
                commits=body.commits,
                reason=body.reason,
            )
            conn.commit()
    except CommitAttestationRefused as exc:
        return _err(exc.code, str(exc))
    return HandlerOutcome(
        result_payload={"item_id": item_id, **result},
        primary_success=True,
    )


def handle_get_merge_receipt(request: FunctionCallRequest) -> HandlerOutcome:
    """The item's newest receipt entry for one branch."""
    item_id = _item_id(request)
    if item_id is None:
        return _err(
            "target_invalid",
            "merge_receipt.get requires target.kind='item' and public_ref (PREFIX-N)",
        )
    try:
        body = GetMergeReceiptRequest.model_validate(request.payload or {})
    except ValidationError as exc:
        return _err("payload_invalid", f"merge receipt query invalid: {exc}")
    try:
        with _connect_rw() as conn:
            entry = document.find_entry(
                conn,
                item_id,
                branch=body.branch,
                target=body.target,
                landed_only=body.landed_only,
            )
    except Exception as exc:  # noqa: BLE001 - surfaced as an advisory refusal
        return _err("merge_receipt_read_failed", str(exc))
    return HandlerOutcome(
        result_payload={
            "item_id": item_id,
            "found": entry is not None,
            "entry": entry,
        },
        primary_success=True,
    )


__all__ = [
    "AttestMergeReceiptCommitsRequest",
    "AttestMergeReceiptCommitsResponse",
    "GetMergeReceiptRequest",
    "GetMergeReceiptResponse",
    "MergeFailure",
    "RecordMergeReceiptRequest",
    "RecordMergeReceiptResponse",
    "handle_attest_merge_receipt_commits",
    "handle_get_merge_receipt",
    "handle_record_merge_receipt",
]
