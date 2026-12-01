"""Signing in through Setup or machine registration repairs revoked aliases."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from runtime.api.cli.credential_repair_support import (
    ACME_TOKEN,
    PROD_TOKEN,
    URL,
    apply_registry as apply_registry,
    registration_server as registration_server,
    saved_approval,
)
from yoke_cli.commands.adapters.machine import machine_register
from yoke_cli.config import (
    credential_repair,
    onboard,
    onboard_machine_registry,
    setup_agent_answering,
    writer,
)
from yoke_contracts.machine_config import secret_files
from yoke_contracts.onboard_destinations import DESTINATION_SERVER

UNVERIFIED = "Yoke could not check connection prod's access. Check it with `yoke --env prod status`."

WRITE_FAILURE = (
    "Yoke could not repair this server's other connections: fake write failure. "
    "Fix that, then run `yoke connect` again."
)


def _repair_problem(server, monkeypatch, problem):
    if problem == "unverified":
        server.unverified.add(PROD_TOKEN)
        return UNVERIFIED

    server.revoked.add(PROD_TOKEN)

    def refuse_write(*_args, **_kwargs):
        raise writer.MachineConfigWriteError("fake write failure")

    monkeypatch.setattr(writer, "share_credential", refuse_write)
    return WRITE_FAILURE


@pytest.mark.parametrize("folder_connection", ["prod", "acme"])
@pytest.mark.parametrize("screen", [True, False], ids=["screen", "agent"])
def test_apply_registers_the_saved_approval_connection(
    registration_server,
    apply_registry,
    monkeypatch,
    tmp_path,
    folder_connection,
    screen,
):
    server = registration_server
    server.save("prod", PROD_TOKEN)
    stored = saved_approval(server, monkeypatch, screen=screen)
    folder = tmp_path / "checkout"
    folder.mkdir()
    with monkeypatch.context() as mapping_env:
        mapping_env.setenv("YOKE_ENV", folder_connection)
        writer.register_project(folder, 1, path=server.config)
    monkeypatch.chdir(folder)
    for _ in range(2):
        report = apply_registry()
        assert report["machine_registry"]["registered"]
        assert server.token("prod") == server.token("acme") == server.active
        assert server.path("acme").samefile(stored.token_file)
    assert server.registrations == [ACME_TOKEN, "fake-registered-1"]


@pytest.mark.parametrize("screen", [True, False], ids=["screen", "agent"])
def test_approval_repairs_before_apply(registration_server, monkeypatch, screen):
    server = registration_server
    server.save("prod", PROD_TOKEN)
    saved_approval(server, monkeypatch, screen=screen)
    assert server.token("prod") == server.token("acme") == ACME_TOKEN


def test_apply_repairs_when_using_a_saved_api_token(
    registration_server,
    apply_registry,
    monkeypatch,
):
    server = registration_server
    old = server.save("prod", ACME_TOKEN)
    server.active = ACME_TOKEN
    server.check_path(secret_files.secret_path_no_create("acme", "token"))

    report = onboard.build_report(
        config_path=server.config,
        env_name="acme",
        api_url=URL,
        destination=DESTINATION_SERVER,
        token=ACME_TOKEN,
        mode="quick",
        apply=True,
        check_identity=False,
    )
    assert report["machine_registry"]["registered"]
    assert "notices" not in report["machine_registry"]
    assert server.token("prod") == server.token("acme") == server.active
    assert not old.exists()


def test_apply_repairs_after_registration_refusal(registration_server, apply_registry):
    server = registration_server
    server.save("prod", PROD_TOKEN)
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    server.revoked.add(PROD_TOKEN)
    server.refuse_registration = True

    assert not apply_registry()["machine_registry"]["registered"]
    assert server.token("prod") == ACME_TOKEN
    assert server.registrations == [ACME_TOKEN]


@pytest.mark.parametrize("name,other", [("acme", "prod"), ("prod", "acme")])
def test_machine_register_repairs_the_other_connection(
    registration_server,
    monkeypatch,
    capsys,
    name,
    other,
):
    server = registration_server
    server.save(name, ACME_TOKEN)
    old = server.save(other, ACME_TOKEN)
    third = server.save("third", ACME_TOKEN)
    server.active = ACME_TOKEN
    monkeypatch.setenv("YOKE_ENV", name)

    capsys.readouterr()
    for _ in range(2):
        assert machine_register(["--json"]) == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out)["success"]
        assert captured.err == ""
        assert all(
            secret not in captured.out for secret in (URL, ACME_TOKEN, server.active)
        )
        assert (
            server.token(other)
            == server.token(name)
            == server.token("third")
            == server.active
        )
        assert not old.exists() and not third.exists()
    assert server.registrations == [ACME_TOKEN, "fake-registered-1"]


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("problem", ["unverified", "write-error"])
def test_apply_surfaces_repair_warnings(
    registration_server,
    apply_registry,
    registered,
    problem,
    monkeypatch,
):
    from yoke_cli.config.onboard_wizard_apply_steps import (
        apply_success_body_from_report,
    )

    server = registration_server
    server.save("prod", PROD_TOKEN)
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    expected = _repair_problem(server, monkeypatch, problem)
    server.refuse_registration = not registered
    monkeypatch.setenv("YOKE_ENV", "acme")

    report = apply_registry()
    outcome = report["machine_registry"]
    assert outcome["registered"] is registered
    notices = json.loads(onboard.dumps_json(report))["machine_registry"].get(
        "notices", ()
    )
    screen = apply_success_body_from_report(None, report)
    rendered_screen = "\n".join(str(widget.render()) for widget in screen)
    shell = SimpleNamespace(
        _applied_report=report,
        result=SimpleNamespace(path_repair=None, project_checkout=None),
        report_path=None,
    )
    completion = setup_agent_answering.AnswerFlow._apply_completion(shell)
    actual = (
        expected in notices,
        expected in onboard.render_human(report),
        expected in rendered_screen,
        completion["next"][0] == expected,
    )
    assert actual == (True, True, True, True), (
        "JSON, text, screen and agent warning visibility"
    )


@pytest.mark.parametrize("problem", ["unverified", "write-error"])
def test_machine_register_reports_repair_failures_only_on_stderr(
    registration_server,
    monkeypatch,
    capsys,
    problem,
):
    server = registration_server
    server.save("prod", PROD_TOKEN)
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    expected = _repair_problem(server, monkeypatch, problem)
    monkeypatch.setenv("YOKE_ENV", "acme")

    capsys.readouterr()
    assert machine_register(["--json"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["success"]
    assert output.err == expected + "\n"
    assert all(
        secret not in (output.out + output.err)
        for secret in (URL, PROD_TOKEN, ACME_TOKEN, server.active)
    )


@pytest.mark.parametrize("refusal", ["registration", "save"])
def test_failed_machine_register_does_not_repair(
    registration_server,
    monkeypatch,
    capsys,
    refusal,
):
    server = registration_server
    server.save("acme", ACME_TOKEN)
    server.active = ACME_TOKEN
    monkeypatch.setenv("YOKE_ENV", "acme")
    server.refuse_registration = refusal == "registration"
    if refusal == "save":

        def fail_save(*_args, **_kwargs):
            raise writer.MachineConfigWriteError("fake write failure")

        monkeypatch.setattr(writer, "set_credential", fail_save)
    monkeypatch.setattr(
        credential_repair,
        "repair_after_rotation",
        lambda *_a, **_kw: pytest.fail("refused registration cannot repair"),
    )

    capsys.readouterr()
    assert machine_register(["--json"]) != 0
    failure = json.loads(capsys.readouterr().out)
    assert failure["success"] is False
    assert server.registrations == [ACME_TOKEN]
    expected = (
        "authentication_revoked"
        if refusal == "registration"
        else "machine_credential_store_failed"
    )
    assert failure["error"]["code"] == expected


def test_local_apply_uses_the_default_dispatch_without_repair(
    apply_registry, monkeypatch
):
    calls = []

    def register(config_path, *, environment=None):
        calls.append(environment)
        return {"registered": True}

    monkeypatch.setattr(onboard_machine_registry, "register_this_machine", register)
    monkeypatch.setattr(
        credential_repair,
        "repair_after_rotation",
        lambda *_a, **_kw: pytest.fail("local registration cannot repair"),
    )
    assert apply_registry(local=True)["machine_registry"] == {"registered": True}
    assert calls == [None]
