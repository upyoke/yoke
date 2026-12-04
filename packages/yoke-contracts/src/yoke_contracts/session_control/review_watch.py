"""The relay's review check: which requests to read, and what each host said.

An item waiting in review on a ``gh`` or ``glab`` sign-in can be read only
by the developer who brought that sign-in, so their machine relay asks the
control plane which requests are due, reads each with the local ``gh`` or
``glab``, and reports the answers. The control plane compares each answer
with the last one it saw and turns what changed into notices for the item's
holder. Nothing here carries a token; the relay reports only what the host
says about the request.

Both directions name the item by ``public_ref``: dispatch removes internal
item ids from every answer and refuses them in every request.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

#: How often one request is read while its item waits in review.
REVIEW_CHECK_SECONDS = 60
#: How long a relay holds a read before another relay of the same person may.
REVIEW_CHECK_LEASE_SECONDS = 300
#: Requests handed to one relay per poll.
REVIEW_CHECK_BATCH_LIMIT = 10
#: How long a relay waits for the provider's host to become reachable (a
#: machine that just logged in may not have its network yet) before it
#: reports the read failed with that cause.
REVIEW_NETWORK_WAIT_SECONDS = 120

#: The read failed because the provider's host never became reachable.
NETWORK_UNREACHABLE = "review_network_unreachable"
#: The relay's own reader crashed on this read; the error names how.
READER_CRASHED = "review_reader_crashed"
#: The relay has no checkout of the item's project to run ``gh``/``glab`` in.
CHECKOUT_MISSING = "review_checkout_missing"


class ReviewCheck(BaseModel):
    """One request a relay should read now, under its lease."""

    model_config = ConfigDict(extra="ignore")
    public_ref: str
    project_id: int
    lease_id: str
    provider: str
    number: str
    source: str = ""
    target: str = ""


class ReviewChecksClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relay_id: str
    machine_id: str
    projects: List[int]


class ReviewChecksClaimResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    checks: List[ReviewCheck] = Field(default_factory=list)


class ReviewCheckResult(BaseModel):
    """What one read found: the request as the host says, or why it failed."""

    model_config = ConfigDict(extra="forbid")
    public_ref: str
    lease_id: str
    request: Optional[Dict[str, Any]] = None
    error_code: str = Field(default="", max_length=128)
    error: str = Field(default="", max_length=2000)


class ReviewChecksReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relay_id: str
    machine_id: str
    projects: List[int]
    results: List[ReviewCheckResult] = Field(
        default_factory=list, max_length=REVIEW_CHECK_BATCH_LIMIT
    )


class ReviewChecksReportResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    recorded: int = 0
    notices: int = 0
    refused: List[Dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "CHECKOUT_MISSING",
    "NETWORK_UNREACHABLE",
    "READER_CRASHED",
    "REVIEW_CHECK_BATCH_LIMIT",
    "REVIEW_CHECK_LEASE_SECONDS",
    "REVIEW_CHECK_SECONDS",
    "REVIEW_NETWORK_WAIT_SECONDS",
    "ReviewCheck",
    "ReviewCheckResult",
    "ReviewChecksClaimRequest",
    "ReviewChecksClaimResponse",
    "ReviewChecksReportRequest",
    "ReviewChecksReportResponse",
]
