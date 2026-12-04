"""Durable custody of a held host during a borrowed operation.

A reset, verify or other operation its holder runs on a lease it already
holds (a reserved plan turn, or a plain lease taken with ``yoke claims
coordination-claim acquire``) marks that claim's reason with the operation's
contract digest while it runs. The mark keeps a second operation off the
lease, and at submit or abort it tells the borrowed lease, which stays held,
from an operation's own lease, which is released. A user can type any reason,
but not the digest of a contract issued later on that lease.
"""

from yoke_core.domain.claim_chain_state import record_claim_reason

_BORROWED = ":operation:"


def turn_in_operation(claim) -> bool:
    from yoke_core.domain.qa_host_turns import HOST_TURN_REASON

    reason = claim.reason or ""
    return reason.startswith(HOST_TURN_REASON) and _BORROWED in reason


def borrowed_by(claim, digest: str) -> bool:
    """Whether the operation issued as *digest* is running on *claim*."""
    return (claim.reason or "").partition(_BORROWED)[2] == digest


def borrow_turn(conn, claim, digest: str) -> None:
    from yoke_core.domain.machine_qa_execution_protocol import MachineQaProtocolError

    reason, _, running = (claim.reason or "").partition(_BORROWED)
    if running and running != digest:
        raise MachineQaProtocolError(
            "test_machine_operation_running: another operation is running on "
            f"lease {claim.id}; finish or abort it before retrying"
        )
    record_claim_reason(conn, claim_id=claim.id, reason=f"{reason}{_BORROWED}{digest}")


def finish_borrow(conn, claim, digest: str) -> None:
    """A replay cannot clear a different operation's custody."""
    reason, _, running = (claim.reason or "").partition(_BORROWED)
    if running and running == digest:
        record_claim_reason(conn, claim_id=claim.id, reason=reason)


# Leases an execution takes for itself; that execution still owns them.
_EXECUTION_REASONS = frozenset(
    {"machine-qa-execution", "test-machine direct operation", "test-machine idle stop"}
)


def holds_plain_lease(conn, lease, actor) -> bool:
    """Whether *lease* is a hold the caller's session took for itself.

    Plan turns and hold-overs (``qa-host-turn:`` reasons), leases a plan
    execution holds, and leases a running execution took for itself are not
    plain holds. A different actor in the same session is refused by the
    lease-owner check, with the conflicting-lease message.
    """
    from yoke_core.domain.host_lease_walk_heartbeat import lease_execution_id
    from yoke_core.domain.qa_host_turns import HOST_TURN_REASON

    if lease is None or not lease.is_active or lease.session_id != actor.session_id:
        return False
    reason = lease.reason or ""
    if reason.startswith(HOST_TURN_REASON) or reason in _EXECUTION_REASONS:
        return False
    return lease_execution_id(conn, lease) is None


def operation_settled(conn, lease, operation: str, digest: str) -> bool:
    """Whether this lease already carries the receipt of the operation *digest*."""
    if operation == "verify":
        from yoke_core.domain.machine_verification_recording import (
            recorded_test_machine_verification as recorded,
        )

        found = recorded(
            conn, test_machine=lease.target.test_machine, lease_id=lease.id,
            contract_digest=digest,
        )
    else:
        from yoke_core.domain.machine_operation_recording import (
            recorded_test_machine_operation,
        )

        found = recorded_test_machine_operation(
            conn, test_machine=lease.target.test_machine, operation=operation,
            lease_id=lease.id, contract_digest=digest,
        )
    return found is not None


def borrowed_operation(conn, lease, actor, mission, digest: str, settled: bool) -> bool:
    """Whether the operation *digest* runs on a lease its caller held before it.

    An operation's own lease is released in the transaction that records its
    receipt, so an active lease already *settled* with this contract's receipt
    was borrowed, and that borrow has already finished.
    """
    from yoke_core.domain.machine_qa_operation_lease import holds_plan_turn

    if mission is not None or not lease.is_active:
        return False
    return settled or borrowed_by(lease, digest) or holds_plan_turn(conn, lease, actor)
