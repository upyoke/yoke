"""Lease-routed exploratory mission CLI behavior."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock

import pytest

from yoke_cli.commands import qa_case
from yoke_cli.commands.qa_mission import qa_mission_host_command, qa_mission_host_copy
from yoke_cli.commands.tool_shaped import resolve_tool_shaped
from yoke_core.domain import agent_mission_host_command_cli


def test_mission_host_command_token_routes_to_detached_adapter() -> None:
    resolved = resolve_tool_shaped(
        [
            "qa",
            "mission",
            "host-command",
            "--item",
            "YOK-42",
            "--execution-id",
            "exec-1",
            "--requirement-id",
            "9",
            "--",
            "whoami",
        ]
    )
    assert resolved is not None
    adapter, rest = resolved
    assert adapter is qa_mission_host_command
    assert rest[-2:] == ["--", "whoami"]


def test_mission_host_command_help_says_stdin_is_not_forwarded(capsys) -> None:
    assert qa_mission_host_command(["--help"]) == 0
    help_text = capsys.readouterr().out
    assert "stdin is closed" in help_text
    assert "a bare `yoke` does not find the installed yoke.cmd" in help_text
    assert "windows_process_start_failed" in help_text
    with pytest.raises(SystemExit):
        agent_mission_host_command_cli.run(["--help"])
    assert "stdin is closed" in capsys.readouterr().out


def test_mission_host_copy_token_routes_to_detached_adapter() -> None:
    resolved = resolve_tool_shaped(
        ["qa", "mission", "host-copy", "--execution-id", "exec-1", "--to", "x"]
    )
    assert resolved is not None
    adapter, rest = resolved
    assert adapter is qa_mission_host_copy
    process = mock.Mock()
    process.wait.return_value = 0
    with (
        mock.patch.object(
            qa_case, "build_actor", return_value=mock.Mock(session_id="mission-session")
        ),
        mock.patch.object(qa_case.subprocess, "Popen", return_value=process) as popen,
    ):
        assert qa_mission_host_copy(rest) == 0
    assert popen.call_args.args[0][1:3] == [
        "-m",
        "yoke_core.domain.agent_mission_host_copy_cli",
    ]


def test_mission_host_command_pins_session_without_mutating_python_argv() -> None:
    requested = [
        "--item",
        "YOK-42",
        "--execution-id",
        "exec-1",
        "--requirement-id",
        "9",
        "--",
        "/usr/bin/python3",
        "-c",
        "import sys,json; print(json.dumps(sys.argv))",
    ]
    process = mock.Mock()
    process.wait.return_value = 0
    with (
        mock.patch.object(
            qa_case, "build_actor", return_value=mock.Mock(session_id="mission-session")
        ),
        mock.patch.object(qa_case.subprocess, "Popen", return_value=process) as popen,
    ):
        assert qa_mission_host_command(requested) == 0

    assert popen.call_args.args[0][3:] == requested
    assert popen.call_args.kwargs["env"]["YOKE_SESSION_ID"] == "mission-session"


def test_mission_host_command_rejects_injected_remote_argument() -> None:
    requested = [
        "--item",
        "YOK-42",
        "--execution-id",
        "exec-1",
        "--requirement-id",
        "9",
        "--",
        "/bin/echo",
        "probe-alive",
    ]
    injected = [*requested, "--session-id", "leaked-session"]
    with (
        mock.patch.object(
            qa_case,
            "_pin_execution_session",
            return_value=(injected, "leaked-session"),
        ),
        mock.patch.object(qa_case.subprocess, "Popen") as popen,
        pytest.raises(RuntimeError, match="forwarded '--session-id'"),
    ):
        qa_mission_host_command(requested)

    popen.assert_not_called()


@pytest.mark.parametrize("machine", [None, "companion-lab"])
def test_host_command_forwards_python_probe_argv_exactly(capsys, machine) -> None:
    response = SimpleNamespace(
        success=True,
        error=None,
        result={"execution": {"operation": "plan_case"}},
    )
    completed = {
        "exit_code": 0,
        "stdout": "[]\n",
        "stderr": "",
        "execution_context": "ssh",
        "session_context_degraded_reason": None,
        "session_context_error_code": None,
    }
    command = [
        "/usr/bin/python3",
        "-c",
        "import sys,json; print(json.dumps(sys.argv))",
    ]
    with (
        mock.patch(
            "yoke_core.domain.qa_composed_dispatch.call_qa_function",
            return_value=response,
        ) as access,
        mock.patch(
            "yoke_core.domain.machine_qa_host_control.register_test_machine_host_control",
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_local_execution."
            "execute_agent_mission_host_command",
            return_value=completed,
        ) as execute,
    ):
        code = agent_mission_host_command_cli.run(
            [
                "--item",
                "YOK-42",
                "--execution-id",
                "exec-1",
                "--requirement-id",
                "9",
                *(["--test-machine", machine] if machine else []),
                "--",
                *command,
            ]
        )

    assert code == 0
    assert json.loads(capsys.readouterr().out)["command_arity"] == len(command)
    assert execute.call_args.kwargs["argv"] == command

    assert access.call_args.kwargs["payload"].get("test_machine") == machine


def test_host_command_result_does_not_echo_sensitive_argv(capsys) -> None:
    response = SimpleNamespace(
        success=True,
        error=None,
        result={"execution": {"operation": "plan_case"}},
    )
    completed = {
        "exit_code": 0,
        "stdout": "signed in\n",
        "stderr": "",
        "execution_context": "ssh",
        "session_context_degraded_reason": None,
        "session_context_error_code": None,
    }
    command = ["credential-cli", "--token", "top-secret"]
    with (
        mock.patch(
            "yoke_core.domain.qa_composed_dispatch.call_qa_function",
            return_value=response,
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_host_control.register_test_machine_host_control",
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_local_execution."
            "execute_agent_mission_host_command",
            return_value=completed,
        ) as execute,
    ):
        code = agent_mission_host_command_cli.run(
            [
                "--item",
                "YOK-42",
                "--execution-id",
                "exec-1",
                "--requirement-id",
                "9",
                "--",
                *command,
            ]
        )

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["command_arity"] == len(command)
    assert "argv" not in payload
    assert "top-secret" not in captured.out
    assert "top-secret" not in captured.err
    assert execute.call_args.kwargs["argv"] == command


@pytest.mark.parametrize(
    ("error", "shown", "hidden"),
    [
        (
            RuntimeError("windows_admin_staging_prepare_failed"),
            "RuntimeError: windows_admin_staging_prepare_failed",
            None,
        ),
        (RuntimeError("ssh --token top-secret failed"), "(RuntimeError)", "top-secret"),
    ],
)
def test_host_command_failure_names_a_safe_reason_code(capsys, error, shown, hidden):
    response = SimpleNamespace(
        success=True, error=None, result={"execution": {"operation": "plan_case"}}
    )
    with (
        mock.patch(
            "yoke_core.domain.qa_composed_dispatch.call_qa_function",
            return_value=response,
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_host_control.register_test_machine_host_control",
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_local_execution."
            "execute_agent_mission_host_command",
            side_effect=error,
        ),
    ):
        code = agent_mission_host_command_cli.run(
            ["--item", "YOK-42", "--execution-id", "exec-1",
             "--requirement-id", "9", "--", "echo", "hi"]
        )

    err = capsys.readouterr().err
    assert code == 2
    assert shown in err
    if hidden:
        assert hidden not in err


def test_host_command_failure_names_host_control_code_and_recovery(capsys):
    from yoke_contracts.machine_qa_failures import HostControlLocalError

    response = SimpleNamespace(
        success=True, error=None, result={"execution": {"operation": "plan_case"}}
    )
    error = HostControlLocalError(
        code="windows_console_not_ready",
        phase="gui_session",
        detail="no interactive Windows session",
        recovery_hint="log on the dedicated desktop, then retry",
    )
    with (
        mock.patch(
            "yoke_core.domain.qa_composed_dispatch.call_qa_function",
            return_value=response,
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_host_control.register_test_machine_host_control",
        ),
        mock.patch(
            "yoke_core.domain.machine_qa_local_execution."
            "execute_agent_mission_host_command",
            side_effect=error,
        ),
    ):
        code = agent_mission_host_command_cli.run(
            ["--item", "YOK-42", "--execution-id", "exec-1",
             "--requirement-id", "9", "--gui-session", "--", "echo", "hi"]
        )

    err = capsys.readouterr().err
    assert code == 2
    assert "windows_console_not_ready" in err
    assert "recovery: log on the dedicated desktop, then retry" in err
