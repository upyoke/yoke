"""Typed payload and response models for ordered QA execution."""

from typing import Any
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel
from yoke_core.domain import qa_plan_execution_abort_reason as abort_reasons


class PlanExecutionBeginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_id: int | None = Field(default=None, ge=1)
    transition_id: str | None = Field(default=None, min_length=1)
    plan: str | None = Field(default=None, min_length=1)
    source_revision: str | None = None
    source_ref: str | None = None
    checkout_path: str | None = None
    expected_branch: str | None = None
    expected_sha: str | None = None
    partition: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    deployment_stage: str | None = Field(default=None, min_length=1)
    deployment_member: str | None = Field(default=None, min_length=1)
    #: The run an item's holder named; resolution validates it and retargets.
    deployment_run_id: str | None = Field(default=None, min_length=1)
    test_machine: str | None = Field(default=None, min_length=1)
    #: Resume a stale-settled mission on its existing roster and host.
    continue_mission: bool = False


class PlanExecutionStateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(min_length=1)


class PlanExecutionHeartbeatRequest(PlanExecutionStateRequest):
    #: Count this session's deliverable messages created after this instant.
    messages_since: AwareDatetime | None = None


class PlanExecutionAdvanceRequest(PlanExecutionStateRequest):
    ordinal: int = Field(ge=0)
    requirement_id: int = Field(ge=1)
    result: dict[str, Any]


class PlanExecutionAbortRequest(PlanExecutionStateRequest):
    reason: str = Field(min_length=1, max_length=abort_reasons.ABORT_REASON_MAX_LENGTH)


class HostHoldoverReceipt(BaseModel):
    """A host the owner's own abort keeps for its next execution, until expiry."""

    claim_id: int
    test_machine: str
    expires_at: str


class PlanExecutionStateResponse(BaseModel):
    settlement: str | None = None
    credited_by: str | None = None
    execution_id: str
    standalone_plan_id: int | None = None
    item_id: int | None = None
    deployment_run_id: str | None = None
    deployment_stage: str | None = None
    deployment_member_item_id: int | None = None
    transition_id: str | None = None
    state: str
    roster_digest: str
    cursor_ordinal: int
    test_machine_lease_id: int | None = None
    continues_execution_id: str | None = None
    # Absent on a row written before executions carried a target: reading and
    # abandoning such a row are supported, running one is refused by name.
    execution_target: dict[str, Any] | None = None
    execution_target_digest: str | None = None

    remaining_requirement_count: int | None = None
    requirements: list[dict[str, Any]]
    results: list[dict[str, Any]]
    #: Absent from servers that only accept results at the cursor.
    host_free_cases_ahead: bool = False
    #: Absent from servers whose check-in refuses ``messages_since``.
    checkin_counts_messages: bool = False
    #: Present when a steering seat's abort recorded a stop for the runner.
    stop_request: dict[str, Any] | None = None
    #: Present on a settled abort: the hosts the owner's session still holds.
    test_machine_holdovers: list[HostHoldoverReceipt] | None = None


class PlanExecutionBeginResponse(RootModel[PlanExecutionStateResponse]):
    pass


class PlanExecutionCheckinResponse(BaseModel):
    abort_requested: bool = False
    execution_id: str
    state: str
    cursor_ordinal: int
    roster_digest: str
    execution_target_digest: str | None = None
    test_machine_lease_id: int | None = None
    heartbeat_at: Any
    timings_ms: dict[str, float] = Field(default_factory=dict)
    deliverable_messages: int = 0
