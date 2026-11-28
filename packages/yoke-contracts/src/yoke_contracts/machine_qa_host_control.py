"""Finite operations and baselines carried by host-control contracts."""

from typing import Literal

HOST_CONTROL_PROTOCOL = "host-control-v1"
HOST_TEST_COMMAND = "/bin/test"
GUI_SESSION_CONTEXT = "gui"
AGENT_MISSION_ARTIFACT_LIMIT = 100
REQUIRED_SESSION_CONTEXT_FIELD = "required_session_context"
VERIFICATION_CHECKS = ("connection", "terminal_bridge")
HOST_BASELINES = ("fresh-host", "shell-preconfigured")
HOST_BASELINE_END_STATE = {
    HOST_BASELINES[0]: ("the host carries its captured user state and no Yoke at all"),
    HOST_BASELINES[1]: (
        "the host carries its captured user state plus the current Yoke "
        "launcher on both shell surfaces; it is NOT a fresh host"
    ),
}
# The destructive operations a person runs against one machine, each recorded
# against the machine under its own name so the last one is always readable.
RESET_OPERATION = "reset"
RESET_OWED_OPERATION = "reset_owed"
GOLDEN_CAPTURE_OPERATION = "golden_capture"
# A verified capture's result names every golden registered beside it for the
# same host and user, across projects, so retention keeps them; or why that is
# unknown. A verify begin names every such golden so verify can find each one.
KEPT_GOLDEN_PATHS_KEY = "kept_golden_paths"
KEPT_GOLDEN_PATHS_UNKNOWN_KEY = "kept_golden_paths_unknown"
REGISTERED_GOLDENS_KEY = "registered_goldens"
BRIDGE_DIAGNOSE_OPERATION = "bridge_diagnose"
VERIFY_OPERATION = "verify"
SCREENSHOT_OPERATION = "screenshot"
PERSISTENT_TERMINAL_BRIDGE_CHECKS = (
    "tmux_session",
    "tmux_input_transcript",
    "gui_screenshot",
)
# The native Windows console bridge, in precondition order: an owned console
# launch, typed input read back from its screen buffer, a desktop capture, and
# removal of everything the diagnosis created.
NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS = (
    "windows_console_launch",
    "windows_console_input_transcript",
    "windows_desktop_screenshot",
    "windows_console_cleanup",
)
TEST_MACHINE_OPERATIONS = (
    VERIFY_OPERATION,
    RESET_OPERATION,
    GOLDEN_CAPTURE_OPERATION,
    BRIDGE_DIAGNOSE_OPERATION,
    SCREENSHOT_OPERATION,
)

RECORDED_TEST_MACHINE_OPERATIONS = tuple(
    operation
    for operation in (*TEST_MACHINE_OPERATIONS, RESET_OWED_OPERATION)
    if operation != VERIFY_OPERATION
)

HostControlOperation = Literal[
    "verify",
    "reset",
    "golden_capture",
    "bridge_diagnose",
    "screenshot",
    "case",
    "plan_case",
    "host_command",
]
