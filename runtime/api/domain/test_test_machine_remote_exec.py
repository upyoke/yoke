"""`yoke test-machine exec` reaches a Test Machine without the operator's ~/.ssh."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any
from types import SimpleNamespace

import pytest

from yoke_contracts.api.function_call import FunctionCallResponse
from yoke_cli.commands import test_machine_desktop_lease as custody
from yoke_cli.commands.adapters import test_machine_exec as adapter
from yoke_core.domain import cloud_machine_power
from yoke_cli.commands.tool_shaped import resolve_tool_shaped
from yoke_harness.test_machine_remote_exec import (
    DEFAULT_EXEC_TIMEOUT_SECONDS,
    RemoteExecRefusal,
    known_hosts_path,
    remote_exec_argv,
    run_remote_command,
)

HOST = "test-mac.example.ts.net"
USER = "tester"
AGENT = {"SSH_AUTH_SOCK": "/tmp/agent.sock"}


def _runner(returncode: int, calls: list[list[str]]):
    def popen(argv: list[str], **kwargs) -> subprocess.Popen:
        calls.append(argv)
        assert kwargs == {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        return subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; sys.stdout.write('output'); "
                f"sys.stderr.write('error'); sys.exit({returncode})",
            ],
            **kwargs,
        )

    return popen


def test_argv_skips_ssh_config_and_pins_keys_under_the_yoke_home(tmp_path) -> None:
    argv = remote_exec_argv(
        host=HOST,
        user=USER,
        known_hosts=known_hosts_path(tmp_path),
        command=["uname", "-a"],
    )

    assert argv[:3] == ["ssh", "-F", "none"]
    assert f"UserKnownHostsFile={tmp_path / 'test-machine' / 'known_hosts'}" in argv
    assert "IdentityFile=none" in argv
    assert "StrictHostKeyChecking=accept-new" in argv
    assert {"ServerAliveInterval=30", "ServerAliveCountMax=3"} <= set(argv)
    # `--` prevents SSH from reading a command word like `-a` as its own flag.
    assert argv[-4:] == ["--", f"{USER}@{HOST}", "uname", "-a"]


def test_exit_status_passes_through_and_the_known_hosts_home_exists(
    tmp_path,
) -> None:
    calls: list[list[str]] = []

    code = run_remote_command(
        host=HOST,
        user=USER,
        command=["exit 7"],
        yoke_home=tmp_path,
        environ=AGENT,
        popen=_runner(7, calls),
    )

    assert code.returncode == 7
    assert code.stdout == "output"
    assert code.stderr == "error"
    assert calls[0][-1] == "exit 7"
    assert known_hosts_path(tmp_path).parent.is_dir()


def test_no_ssh_agent_refuses_before_connecting(tmp_path) -> None:
    calls: list[list[str]] = []

    with pytest.raises(RemoteExecRefusal) as refusal:
        run_remote_command(
            host=HOST,
            user=USER,
            command=["true"],
            yoke_home=tmp_path,
            environ={},
            popen=_runner(0, calls),
        )

    assert refusal.value.code == "test_machine_ssh_agent_unavailable"
    assert "ssh-add -l" in refusal.value.recovery
    assert calls == []


def test_a_connection_failure_names_the_pinned_key_reset(tmp_path) -> None:
    with pytest.raises(RemoteExecRefusal) as refusal:
        run_remote_command(
            host=HOST,
            user=USER,
            command=["true"],
            yoke_home=tmp_path,
            environ=AGENT,
            popen=_runner(255, []),
        )

    assert refusal.value.code == "test_machine_ssh_failed"
    assert (
        f"ssh-keygen -R {HOST} -f {known_hosts_path(tmp_path)}"
        in refusal.value.recovery
    )


def _detail(
    lease: dict[str, Any] | None, os_name: str = "macos"
) -> FunctionCallResponse:
    return FunctionCallResponse(
        success=True,
        function="test_machine.get",
        version="v1",
        result={
            "test_machine": "test-mac",
            "settings": {"host": HOST, "user": USER, "os": os_name},
            "active_lease": lease,
        },
    )


@pytest.fixture
def cli(monkeypatch, tmp_path):
    ran: list[dict[str, Any]] = []
    monkeypatch.setattr(adapter, "_helpers", SimpleNamespace(ensure_handlers_loaded=lambda: None))
    monkeypatch.setattr(
        adapter,
        "build_actor",
        lambda session_id=None: type("Actor", (), {"session_id": "mine"})(),
    )
    monkeypatch.setattr(adapter.machine_config, "yoke_home", lambda: Path(tmp_path))
    held = FunctionCallResponse(
        success=True, function="c", version="v1", result={"claim_id": 7}
    )
    monkeypatch.setattr(custody.dispatcher, "call_dispatcher", lambda **_: held)
    monkeypatch.setattr(cloud_machine_power, "power_on", lambda *a, **k: None)
    monkeypatch.setattr(
        "yoke_harness.test_machine_remote_exec.run_remote_command",
        lambda **kwargs: (
            ran.append(kwargs) or subprocess.CompletedProcess([], 0, "", "")
        ),
    )

    def invoke(
        argv: list[str], *, lease: dict[str, Any] | None = None, os_name: str = "macos"
    ) -> int:
        monkeypatch.setattr(
            adapter, "call_dispatcher", lambda **_: _detail(lease, os_name)
        )
        return adapter.test_machine_exec(argv)

    invoke.ran = ran  # type: ignore[attr-defined]
    return invoke


def test_the_command_is_routed_as_a_test_machine_subcommand() -> None:
    resolved = resolve_tool_shaped(["test-machine", "exec", "--project", "yoke"])

    assert resolved is not None
    assert resolved[0] is adapter.test_machine_exec


def test_exec_runs_as_the_capability_user_at_its_host(cli) -> None:
    assert cli(["--", "uname", "-a"]) == 0

    assert cli.ran == [
        {
            "host": HOST,
            "cloud_instance_id": None,
            "user": USER,
            "command": ["uname", "-a"],
            "yoke_home": cli.ran[0]["yoke_home"],
            "timeout": DEFAULT_EXEC_TIMEOUT_SECONDS,
        }
    ]


def test_a_host_leased_by_another_session_is_refused(cli, capsys) -> None:
    lease = {"session_id": "theirs", "item": {"ref": "QA-1"}}

    assert cli(["--", "true"], lease=lease) == 1

    err = capsys.readouterr().err
    assert "test_machine_leased" in err
    assert "session theirs for QA-1" in err
    assert "`method_config.os`" in err
    assert cli.ran == []


def test_the_lease_holder_itself_may_run_commands(cli) -> None:
    assert cli(["--", "true"], lease={"session_id": "mine"}) == 0
    assert len(cli.ran) == 1


def test_a_missing_remote_command_is_a_usage_error(cli, capsys) -> None:
    assert cli([]) == 2
    assert "after `--`" in capsys.readouterr().err


def _streamed_result(result):
    print(result.stdout or "", end="")
    print(result.stderr or "", end="", file=sys.stderr)
    return result


@pytest.mark.parametrize(
    "output",
    [
        "Your macOS login keychain is locked",
        "Not logged in · Please run /login",
        "User interaction is not allowed",
    ],
)
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_macos_ssh_exec_names_keychain_context_and_gui_recovery(
    cli, monkeypatch, capsys, output, stream
) -> None:
    result = subprocess.CompletedProcess([], 7, "", "")
    setattr(result, stream, output)
    monkeypatch.setattr(
        "yoke_harness.test_machine_remote_exec.run_remote_command",
        lambda **_: _streamed_result(result),
    )

    assert cli(["--", "claude", "-p", "hello"]) == 1

    captured = capsys.readouterr()
    assert output in getattr(captured, "out" if stream == "stdout" else "err")
    assert "macos_login_keychain_context_unavailable" in captured.err
    assert "not a sign-in diagnosis" in captured.err
    assert "Verify the command through the GUI Terminal bridge first" in captured.err
    assert "yoke qa mission host-command --execution-id ID" in captured.err
    assert "--requirement-id N --gui-session -- ARGV..." in captured.err
    assert captured.err.count("recovery:") == 1


@pytest.mark.parametrize(
    ("os_name", "returncode", "stderr"),
    [
        ("macos", 7, "unrelated failure"),
        ("macos", 7, "Not logged in"),
        ("macos", 0, "Your macOS login keychain is locked"),
        ("linux", 7, "Not logged in · Please run /login"),
        ("linux", 7, "User interaction is not allowed"),
    ],
)
def test_unrelated_successful_and_non_macos_exec_keep_output_and_exit(
    cli, monkeypatch, capsys, os_name, returncode, stderr
) -> None:
    monkeypatch.setattr(
        "yoke_harness.test_machine_remote_exec.run_remote_command",
        lambda **_: _streamed_result(
            subprocess.CompletedProcess([], returncode, "original output", stderr)
        ),
    )

    assert cli(["--", "command"], os_name=os_name) == returncode
    captured = capsys.readouterr()
    assert captured.out == "original output"
    assert captured.err == stderr


def test_exec_help_teaches_keychain_harnesses_use_the_gui_bridge(capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        adapter.test_machine_exec(["--help"])
    assert exit_info.value.code == 0
    help_text = capsys.readouterr().out
    assert "claude, cursor-agent" in help_text
    assert "--gui-session" in help_text


@pytest.mark.parametrize("instance", [None, "i-0123456789abcdef0"])
def test_cloud_key_alias_is_shared_by_all_ssh_routes(instance, tmp_path):
    from yoke_harness.test_machine_remote_exec import remote_exec_argv
    from yoke_harness.desktop_access import _ssh_args
    from yoke_harness.ssh_test_machine_transport import SshTestMachineTransport
    from yoke_harness.machine_gui_command import _GuiSshControl
    from unittest.mock import patch
    import subprocess

    settings = {"host": "192.0.2.1", "user": "qa", "os": "linux"}
    if instance:
        settings["cloud_instance_id"] = instance
    transport = object.__new__(SshTestMachineTransport)
    transport._key_path, transport._host, transport._user, transport._control_path = (
        tmp_path / "key",
        settings["host"],
        "qa",
        tmp_path / "socket",
    )
    from yoke_harness.test_machine_remote_exec import host_key_options

    transport._host_key_options = host_key_options(settings)
    argvs = [
        remote_exec_argv(
            host=settings["host"],
            user="qa",
            known_hosts=tmp_path / "hosts",
            command=["true"],
            cloud_instance_id=instance,
        ),
        _ssh_args(settings, tmp_path / "key", "none"),
        transport._ssh_argv("true"),
    ]
    with patch(
        "yoke_harness.machine_gui_command.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, "", ""),
    ) as run:
        _GuiSshControl(settings, tmp_path, None)._run("true")
        argvs.append(run.call_args.args[0])
    for argv in argvs:
        assert (f"HostKeyAlias={instance}" in argv) is bool(instance)
        assert not any(option.startswith("HostKeyAlias=192.") for option in argv)


@pytest.mark.parametrize("os_name", ["wsl", "windows", "linux", "macos"])
def test_exec_uses_the_declared_os_command_transport(cli, os_name) -> None:
    assert cli(["--", "tool.exe", "value"], os_name=os_name) == 0
    sent = cli.ran[-1]["command"]
    if os_name == "wsl":
        from yoke_contracts.windows_wsl_command import windows_wsl_command

        assert sent == [windows_wsl_command("tool.exe value")]
    elif os_name == "windows":
        import base64

        assert sent[0].startswith(
            "powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand "
        )
        script = base64.b64decode(sent[0].split()[-1]).decode("utf-16-le")
        assert "$info.FileName='tool.exe'" in script
        assert "$info.Arguments='value'" in script
        assert "wsl.exe" not in script
    else:
        assert sent == ["tool.exe", "value"]
