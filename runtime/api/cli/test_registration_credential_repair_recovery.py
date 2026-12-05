"""Credential repair remains safe across Setup retries and interrupted writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runtime.api.cli.credential_repair_support import (
    ACME_TOKEN,
    PROD_TOKEN,
    URL,
    apply_registry as apply_registry,
    registration_server as registration_server,
    saved_approval,
)
from yoke_cli.config import credential_repair, writer
from yoke_cli.config import onboard_wizard_flow_machine_admission as admission
from yoke_contracts.machine_authorization import HostedMachineCredential
from yoke_contracts.machine_config import reader, secret_files


def test_agent_clears_used_approval_before_interruptible_repair(
    registration_server,
    tmp_path,
    monkeypatch,
    capsys,
):
    from runtime.api.cli.setup_agent_approvals_test_support import (
        Server,
        VERIFIED,
        _saved,
    )
    from runtime.api.cli.setup_agent_test_support import (
        AgentDriver,
        isolate_agent_setup,
    )
    from yoke_cli.config import hosted_machine_authorization, yoke_token_verify

    server = registration_server
    server.check_path(secret_files.secret_path_no_create("acme", "token"))
    isolate_agent_setup(tmp_path, monkeypatch)
    capsys.readouterr()
    approvals = Server()
    monkeypatch.setattr(hosted_machine_authorization, "start", approvals.start)
    monkeypatch.setattr(hosted_machine_authorization, "poll_once", approvals.poll_once)
    monkeypatch.setattr(yoke_token_verify, "verify", lambda *_: VERIFIED)
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )
    drive = AgentDriver(capsys)
    assert drive("project.mode=machine-only")[0] == 0
    code, steps = drive("connect.destination=hosted")
    assert (code, steps[-1]["state"]) == (0, "browser"), steps
    approvals.polls = [
        HostedMachineCredential(api_url=URL, org="acme", token=ACME_TOKEN)
    ]

    def interrupt(name, *, path):
        assert name == "acme"
        assert str(path) == str(server.config)
        assert _saved()["pending_approval"] is None
        assert server.token("acme") == ACME_TOKEN
        raise KeyboardInterrupt

    monkeypatch.setattr(credential_repair, "repair_after_rotation", interrupt)
    code, steps = drive()
    assert (code, steps[-1]["reason"]) == (1, "setup_interrupted"), steps
    assert _saved()["pending_approval"] is None
    assert server.token("acme") == ACME_TOKEN
    assert approvals.started == ["CODE-1"]


def test_approval_repair_error_leaves_sign_in_usable_for_apply(
    registration_server,
    apply_registry,
    monkeypatch,
):
    server = registration_server
    server.save("prod", PROD_TOKEN)

    def fail_check(*_args, **_kwargs):
        raise RuntimeError(f"private diagnostics {URL} {PROD_TOKEN}")

    with monkeypatch.context() as approval:
        approval.setattr(writer, "same_server_credentials", fail_check)
        stored = saved_approval(server, approval, screen=True)
        assert server.token("acme") == ACME_TOKEN
        assert credential_repair.repair_after_rotation("acme", path=server.config) == (
            "Yoke could not repair this server's other connections: RuntimeError. "
            "Fix that, then run `yoke connect` again.",
        )
    assert apply_registry()["machine_registry"]["registered"]
    assert server.token("prod") == server.token("acme") == server.active
    assert server.path("acme").samefile(stored.token_file)


def test_repair_checks_only_distinct_tokens_at_the_saved_address(registration_server):
    server = registration_server
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    same_server = server.save("prod", PROD_TOKEN)
    other_server = server.save("external", "fake-external", url=URL + "/other-org")
    working = server.save("working", "fake-working")
    unknown = server.save("unknown", "fake-unknown")
    server.unverified.add("fake-unknown")
    server.revoked.add(PROD_TOKEN)

    assert credential_repair.repair_after_rotation("acme", path=server.config) == (
        "Yoke could not check connection unknown's access. Check it with `yoke --env unknown status`.",
    )
    assert server.path("prod") == server.path("acme")
    server.save("acme-alias", "fake-alias-prior")
    entry = reader.active_connection(server.config, explicit_env="acme-alias")
    writer.share_credential(
        "acme", {"acme-alias": entry["credential_source"]}, path=server.config
    )
    assert server.path("acme-alias") == server.path("acme")
    assert not same_server.exists()
    for name, token_path in (
        ("external", other_server),
        ("working", working),
        ("unknown", unknown),
    ):
        assert server.path(name) == token_path
        assert token_path.is_file()

    assert credential_repair.repair_after_rotation("acme", path=server.config) == (
        "Yoke could not check connection unknown's access. Check it with `yoke --env unknown status`.",
    )
    assert server.path("acme-alias") == server.path("acme")


@pytest.mark.parametrize("interrupted", [False, True], ids=["write-error", "interrupt"])
def test_failed_repair_rolls_back_retired_credential(
    registration_server, monkeypatch, interrupted
):
    from yoke_cli.config import writer_credential_share

    server = registration_server
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    old = server.save("prod", PROD_TOKEN)
    server.revoked.add(PROD_TOKEN)

    def refuse_write(*_args, **_kwargs):
        assert not old.exists()
        if interrupted:
            raise KeyboardInterrupt
        raise writer.MachineConfigWriteError(
            f"config write denied at {URL}, token={PROD_TOKEN}"
        )

    monkeypatch.setattr(writer_credential_share, "write_payload", refuse_write)
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            credential_repair.repair_after_rotation("acme", path=server.config)
    else:
        assert credential_repair.repair_after_rotation("acme", path=server.config) == (
            "Yoke could not repair this server's other connections: config write denied at "
            "<redacted> token=<redacted>. Fix that, then run `yoke connect` again.",
        )
    assert server.path("prod") == old
    assert server.token("prod") == PROD_TOKEN
    assert server.token("acme") == ACME_TOKEN


@pytest.mark.parametrize("retry", ["retry", "resume"])
def test_agent_replay_and_resumed_apply_preserve_both_connections(
    registration_server,
    apply_registry,
    tmp_path,
    monkeypatch,
    capsys,
    retry,
):
    from runtime.api.cli.setup_agent_approvals_test_support import (
        Server,
        VERIFIED,
        _saved,
    )
    from runtime.api.cli.setup_agent_test_support import (
        AgentDriver,
        isolate_agent_setup,
    )
    from yoke_cli.commands.adapters import onboard_apply
    from yoke_cli.config import (
        hosted_machine_authorization,
        onboard_apply_runtime,
        yoke_token_verify,
    )

    server = registration_server
    server.save("prod", PROD_TOKEN)
    server.check_path(secret_files.secret_path_no_create("acme", "token"))
    real_apply = onboard_apply.apply_with_durable_report
    isolate_agent_setup(tmp_path, monkeypatch)

    def apply(kwargs, tui_progress=None, **_options):
        return real_apply(
            {**kwargs, "path_repair": {}, "check_identity": False},
            tui_progress=tui_progress,
            install_health=False,
        )

    monkeypatch.setattr(onboard_apply, "apply_with_durable_report", apply)
    monkeypatch.setattr(admission.setup_release_start, "check_at_apply", lambda _: None)
    monkeypatch.setattr(
        admission.setup_release_start, "check_at_start", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )
    monkeypatch.setattr(yoke_token_verify, "verify", lambda *_: VERIFIED)
    approvals = Server()
    monkeypatch.setattr(hosted_machine_authorization, "start", approvals.start)
    monkeypatch.setattr(hosted_machine_authorization, "poll_once", approvals.poll_once)
    capsys.readouterr()
    drive = AgentDriver(capsys)
    assert (
        drive.replayed("project.mode=machine-only")["key"]
        == "connect.saved_destination"
    )
    assert drive.replayed("connect.saved_destination=hosted")["state"] == "browser"
    server.active = ACME_TOKEN
    server.revoked.add(PROD_TOKEN)
    approvals.polls = [
        HostedMachineCredential(api_url=URL, org="acme", token=ACME_TOKEN)
    ]
    assert drive.replayed()["key"] == "github.machine"
    assert _saved()["pending_approval"] is None
    assert server.token("prod") == server.token("acme") == ACME_TOKEN
    assert drive.replayed("github.machine=skip")["key"] == "review.confirm"

    def fail_after_registration(*_args, **_kwargs):
        raise RuntimeError("fake late Apply failure")

    with monkeypatch.context() as fail:
        fail.setattr(
            onboard_apply_runtime.onboard_session_relay,
            "apply",
            fail_after_registration,
        )
        code, lines = drive("review.confirm=apply")
    failed = lines[-1]
    assert (code, failed["reason"]) == (1, "setup_apply_failed"), lines
    assert server.token("prod") == server.token("acme") == server.active
    record = json.loads(Path(failed["report_path"]).read_text(encoding="utf-8"))
    run_id = record["run_id"]
    assert f"--resume {run_id}" in failed["answer_command"]
    code, lines = drive(f"review.apply_failed={retry}", flags=("--resume", run_id))
    assert (code, lines[-1]["state"]) == (0, "done"), lines
    assert server.token("prod") == server.token("acme") == server.active
    assert approvals.started == ["CODE-1"]
    assert server.registrations == [ACME_TOKEN, "fake-registered-1"]


def test_invite_sign_in_survives_a_failed_repair(registration_server, monkeypatch):
    from types import SimpleNamespace

    from runtime.api.cli.setup_agent_test_support import run_checks_inline

    server = registration_server
    server.save("prod", PROD_TOKEN)
    server.check_path(secret_files.secret_path_no_create("acme", "token"))
    credential = HostedMachineCredential(api_url=URL, org="acme", token=ACME_TOKEN)
    monkeypatch.setattr(
        admission.teammate_invite_redemption, "redeem", lambda *_a, **_k: credential
    )
    monkeypatch.setattr(admission.yoke_token_verify, "verify", lambda *_: {"ok": True})
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )
    monkeypatch.setattr(admission.authorization, "_machine_identity", lambda: {})
    attempted = []

    def unavailable(name, *, path):
        attempted.append((name, path))
        raise RuntimeError("fake repair error")

    monkeypatch.setattr(writer, "same_server_credentials", unavailable)
    accepted = []
    shell = SimpleNamespace(
        result=SimpleNamespace(
            api_url=URL, config_path=server.config, destination="server"
        ),
        _run_facts=SimpleNamespace(record=lambda *_: None),
        _private_connect_alias=None,
        _goto_yoke_verify_success=accepted.append,
        _goto_invite_error=lambda _error: pytest.fail(
            "repair failure became an invite failure"
        ),
        _run_checking=None,
    )
    run_checks_inline(monkeypatch, shell)
    admission.MachineAdmissionChoiceFlow._redeem_invite_code(shell, "fake-invite")
    assert attempted == [("acme", server.config)]
    assert accepted == [{"ok": True}]
    assert shell.result.env_name == "acme"
    assert server.token("acme") == ACME_TOKEN
