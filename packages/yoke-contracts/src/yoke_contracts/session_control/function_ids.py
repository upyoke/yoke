"""Closed registered-function vocabulary for session control."""

MESSAGE_FUNCTION_IDS = (
    "session_control.message.preview",
    "session_control.message.send",
    "session_control.message.list",
    "session_control.message.get",
    "session_control.message.acknowledge",
    "session_control.message.cancel",
    "session_control.message.lease",
)

LAUNCH_FUNCTION_IDS = (
    "session_control.launch.preview",
    "session_control.launch.create",
    "session_control.launch.get",
    "session_control.launch.list",
    "session_control.launch.cancel",
    "session_control.launch.retry",
    "session_control.launch.reconcile",
)

RELAY_LIST_FUNCTION_ID = "session_control.relay.list"
RELAY_CLAIM_FUNCTION_ID = "session_control.relay.claim"
RELAY_REPORT_FUNCTION_ID = "session_control.relay.report"
#: The machine's report that a session's native process is verifiably gone.
RELAY_LIVENESS_FUNCTION_ID = "session_control.relay.liveness"
#: The machine's report that a session's native turn is already over.
RELAY_TURN_END_FUNCTION_ID = "session_control.relay.turn_end"
#: The machine's question which of its idle native hosts' sessions have
#: ended, and its report of the hosts it reclaimed.
RELAY_IDLE_HOSTS_FUNCTION_ID = "session_control.relay.idle_hosts"
#: The machine's question which review requests it should read now with its
#: own ``gh`` or ``glab``, and its report of what each host said.
RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID = "session_control.relay.review_checks.claim"
RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID = "session_control.relay.review_checks.report"

RELAY_FUNCTION_IDS = (
    RELAY_LIST_FUNCTION_ID,
    RELAY_CLAIM_FUNCTION_ID,
    RELAY_REPORT_FUNCTION_ID,
    RELAY_LIVENESS_FUNCTION_ID,
    RELAY_TURN_END_FUNCTION_ID,
    RELAY_IDLE_HOSTS_FUNCTION_ID,
    RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
    RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
)

#: The any-seat read of one machine-local relay, watcher, or diagnostic file.
EVIDENCE_GET_FUNCTION_ID = "session_control.evidence.get"
EVIDENCE_FUNCTION_IDS = (EVIDENCE_GET_FUNCTION_ID,)

QUALIFICATION_FUNCTION_IDS = ("session_control.qualification.open",)

SESSION_FUNCTION_IDS = (
    "session_control.session.terminate",
    "session_control.session.wake",
)

SURFACE_POLICY_FUNCTION_IDS = (
    "session_control.surface_policy.disable",
    "session_control.surface_policy.enable",
    "session_control.surface_policy.list",
)

SESSION_CONTROL_FUNCTION_IDS = (
    *MESSAGE_FUNCTION_IDS,
    *LAUNCH_FUNCTION_IDS,
    *RELAY_FUNCTION_IDS,
    *EVIDENCE_FUNCTION_IDS,
    *QUALIFICATION_FUNCTION_IDS,
    *SESSION_FUNCTION_IDS,
    *SURFACE_POLICY_FUNCTION_IDS,
)

__all__ = [
    "EVIDENCE_FUNCTION_IDS",
    "EVIDENCE_GET_FUNCTION_ID",
    "LAUNCH_FUNCTION_IDS",
    "MESSAGE_FUNCTION_IDS",
    "QUALIFICATION_FUNCTION_IDS",
    "RELAY_CLAIM_FUNCTION_ID",
    "RELAY_FUNCTION_IDS",
    "RELAY_IDLE_HOSTS_FUNCTION_ID",
    "RELAY_LIST_FUNCTION_ID",
    "RELAY_LIVENESS_FUNCTION_ID",
    "RELAY_REPORT_FUNCTION_ID",
    "RELAY_TURN_END_FUNCTION_ID",
    "SESSION_FUNCTION_IDS",
    "SESSION_CONTROL_FUNCTION_IDS",
    "SURFACE_POLICY_FUNCTION_IDS",
]
