"""A native console that never starts leaves its case unstarted, not failed."""

from __future__ import annotations

from runtime.api.domain.machine_qa_terminal_recipe_test_support import recipe
from yoke_contracts.machine_qa_failures import WINDOWS_TERMINAL_LAUNCH_TIMEOUT
from yoke_contracts.test_machine_types import HostActionResult
from yoke_core.domain import native_windows_terminal_recipe
from yoke_core.domain.coordination_claim_record import CoordinationClaim
from yoke_core.domain.host_control_runner import (
    TestMachineMaterial as MachineMaterial,
)
from yoke_core.domain.machine_qa_execution import MachineQaLease
from yoke_core.domain.work_claim_targets import make_qa_admission_target


class _SilentConsole:
    """A console whose task starts but never reports its process."""

    def __init__(self) -> None:
        self.closed = False

    def launch(self, entry_surface, size):
        return False

    def close(self) -> bool:
        self.closed = True
        return True


def test_interactive_recipe_names_a_console_that_never_started() -> None:
    console = _SilentConsole()
    config = {**recipe(mode="interactive"), "actions": []}

    result = native_windows_terminal_recipe._interactive(
        None, console, "yoke setup", "done", config, None, (), (120, 40), ()
    )

    assert not result.ok
    assert result.error_code == WINDOWS_TERMINAL_LAUNCH_TIMEOUT
    assert "unlock" not in result.evidence["recovery"].lower()
    assert console.closed


class _LaunchTimeoutControl:
    def run_terminal_recipe(self, **_kwargs: object) -> HostActionResult:
        return HostActionResult(
            False,
            {"recovery": "rerun", "terminal_backend": "windows-console"},
            WINDOWS_TERMINAL_LAUNCH_TIMEOUT,
        )


def test_launch_timeout_blocks_the_case_on_its_precondition() -> None:
    execution = MachineQaLease(
        conn=None,
        control=_LaunchTimeoutControl(),
        material=MachineMaterial(
            project_id=1,
            project="yoke",
            settings={
                "resource_name": "windows-native-lab",
                "host": "windows-native-lab.local",
                "user": "tester",
                "os": "windows",
                "operating_notes": "",
            },
            secrets={"ssh_private_key": "top-secret"},
        ),
        lease=CoordinationClaim(
            id=1,
            target=make_qa_admission_target("windows-native-lab"),
            session_id="server-owned",
            claimed_at="now",
        ),
        owns_lease=False,
    )

    result = execution.execute(
        method_id="terminal-check",
        method_config=recipe(),
        entry_surface="yoke setup",
        required_completion="done",
    )

    assert result.case_outcome == "blocked_on_precondition"
    assert result.verdict == "blocked"
    assert result.error_code == WINDOWS_TERMINAL_LAUNCH_TIMEOUT
    assert result.evidence["case_started"] is False
