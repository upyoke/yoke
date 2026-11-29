"""One pull or merge request a landing goes through review on.

A review host is the repository's site as one sign-in sees it: the Yoke
GitHub App, the developer's ``gh``, or the developer's ``glab``. Every host
answers the same four questions — is a request open for this branch, open
one, what does it say now, merge it pinned to a commit — in this one shape,
so the landing that waits on review is written once.

Yoke stores no site token: each host acts with the sign-in that already
reaches the repository.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional, Protocol

PROVIDER_APP = "yoke-app"
PROVIDER_GH = "gh"
PROVIDER_GLAB = "glab"
PROVIDERS = (PROVIDER_APP, PROVIDER_GH, PROVIDER_GLAB)

OPEN = "open"
MERGED = "merged"
CLOSED = "closed"

CHECKS_PASSED = "passed"
CHECKS_PENDING = "pending"
CHECKS_FAILED = "failed"
CHECKS_NONE = "none"

# How a pinned merge came back.
MERGE_DONE = "merged"
MERGE_HEAD_MOVED = "head_moved"
MERGE_NOT_ALLOWED = "not_allowed"
MERGE_REFUSED = "refused"


class ReviewHostError(RuntimeError):
    """A named refusal from a review host; the message names the recovery."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ReviewRequest:
    """What the host says about one request right now.

    ``approved_head`` is true only when an approval that counts covers
    ``head_sha`` itself; an approval of an earlier commit does not.
    ``can_merge`` is ``False`` when this sign-in may not merge it (a
    maintainer must), ``None`` when the host does not say before trying.
    ``blocker`` is the host's own word for what still holds it, if any.
    ``review_rule`` is true when the target's own rules require a review,
    whether or not one is still owed. ``comments`` counts the conversation
    the host shows (comments and reviews), so a rise means someone wrote.
    """

    provider: str
    number: str
    url: str
    source: str
    target: str
    head_sha: str
    state: str
    draft: bool = False
    approved_head: bool = False
    review_required: bool = False
    review_rule: bool = False
    changes_requested: tuple[str, ...] = field(default=())
    checks: str = CHECKS_NONE
    failed_checks: tuple[str, ...] = field(default=())
    can_merge: Optional[bool] = None
    behind: bool = False
    conflicted: bool = False
    blocker: str = ""
    merge_sha: str = ""
    squash: bool = False
    comments: int = 0

    def describe(self) -> str:
        return f"{self.url or ('request ' + self.number)}"


@dataclass(frozen=True)
class MergeAnswer:
    """A pinned merge's outcome and the host's own message."""

    status: str
    message: str = ""
    merge_sha: str = ""


@dataclass(frozen=True)
class RecordedRequest:
    """The request a landing submitted, as the item's merge receipt keeps it."""

    provider: str
    number: str
    url: str
    source: str
    target: str
    submitted_sha: str

    def payload(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_payload(cls, raw: Any) -> Optional["RecordedRequest"]:
        if not isinstance(raw, Mapping):
            return None
        values = {key: str(raw.get(key) or "").strip() for key in cls.__annotations__}
        if not (values["provider"] and values["number"] and values["submitted_sha"]):
            return None
        return cls(**values)


def request_snapshot(request: ReviewRequest) -> dict[str, Any]:
    """``request`` as plain JSON values, for a report or a stored state."""
    snapshot = asdict(request)
    snapshot["changes_requested"] = list(request.changes_requested)
    snapshot["failed_checks"] = list(request.failed_checks)
    return snapshot


def request_from_snapshot(raw: Any) -> Optional[ReviewRequest]:
    """The request a :func:`request_snapshot` describes; ``None`` if it cannot."""
    if not isinstance(raw, Mapping):
        return None
    known = set(ReviewRequest.__dataclass_fields__)
    values = {key: value for key, value in raw.items() if key in known}
    for key in ("changes_requested", "failed_checks"):
        values[key] = tuple(str(entry) for entry in values.get(key) or ())
    try:
        values["comments"] = max(0, int(values.get("comments") or 0))
        request = ReviewRequest(**values)
    except (TypeError, ValueError):
        return None
    if request.provider not in PROVIDERS or not request.number or request.state not in (
        OPEN, MERGED, CLOSED
    ):
        return None
    return request


class ReviewHost(Protocol):
    """One repository's review site, reached with one sign-in."""

    provider: str

    def find_open(self, source: str, target: str) -> Optional[ReviewRequest]: ...

    def open_request(self, source: str, target: str, title: str, body: str) -> ReviewRequest: ...

    def read(self, number: str) -> ReviewRequest: ...

    def merge(self, number: str, head_sha: str, *, squash: bool) -> MergeAnswer: ...


__all__ = [
    "CHECKS_FAILED",
    "CHECKS_NONE",
    "CHECKS_PASSED",
    "CHECKS_PENDING",
    "CLOSED",
    "MERGED",
    "MERGE_DONE",
    "MERGE_HEAD_MOVED",
    "MERGE_NOT_ALLOWED",
    "MERGE_REFUSED",
    "MergeAnswer",
    "OPEN",
    "PROVIDERS",
    "PROVIDER_APP",
    "PROVIDER_GH",
    "PROVIDER_GLAB",
    "RecordedRequest",
    "ReviewHost",
    "ReviewHostError",
    "ReviewRequest",
    "request_from_snapshot",
    "request_snapshot",
]
