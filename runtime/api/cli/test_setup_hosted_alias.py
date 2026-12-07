"""Setup saves a hosted or invited sign-in under the name ``--env`` gives it."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.api.cli.credential_repair_support import (
    ACME_TOKEN,
    PROD_TOKEN,
    URL,
    registration_server as registration_server,
)
from runtime.api.cli.setup_agent_test_support import AgentDriver, isolate_agent_setup
from yoke_cli.commands.adapters import onboard_interactive
from yoke_cli.config import hosted_machine_authorization, setup_agent_approvals
from yoke_cli.config import onboard_wizard_flow_hosted_machine as hosted
from yoke_cli.config import onboard_wizard_flow_machine_admission as admission
from yoke_cli.config import yoke_token_verify
from yoke_contracts import onboard_destinations as destinations
from yoke_contracts.machine_authorization import (
    HostedMachineCredential,
    PendingMachineAuthorization,
)
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.machine_config import secret_files

HOSTED = "https://app.upyoke.com"
ORG_URL = HOSTED + "/api/orgs/acme"
VERIFIED = {"ok": True, "actor": {"label": "Test Person"}, "orgs": [], "projects": []}


def _parsed(env_name, connect_url=HOSTED):
    return SimpleNamespace(
        connect_url=connect_url,
        env_name=env_name,
        config_path=None,
        api_url=None,
        token=None,
        token_file=None,
        quick=False,
        advanced=False,
        project_mode=None,
        project_checkout=None,
        project_slug=None,
        project_clone_outcome=None,
        apply=False,
        post_install=False,
        machine_github=None,
    )


@pytest.mark.parametrize(
    "destination,env_name,expected",
    [
        (destinations.DESTINATION_HOSTED, "qa-a", "qa-a"),
        (destinations.DESTINATION_HOSTED, None, None),
        (destinations.DESTINATION_HOSTED, destinations.ENV_PRODUCTION, None),
        (destinations.DESTINATION_HOSTED, destinations.ENV_STAGE, None),
        (destinations.DESTINATION_SERVER, "private-lab", "private-lab"),
        (destinations.DESTINATION_SERVER, destinations.ENV_PRODUCTION, "prod"),
    ],
)
def test_wizard_defaults_keep_an_explicit_name(monkeypatch, destination, env_name, expected):
    monkeypatch.delenv("YOKE_ENV", raising=False)
    defaults = onboard_interactive.wizard_defaults(
        _parsed(env_name), env_name or "prod", "quick", destination
    )
    assert defaults.private_connect_alias == expected


@pytest.mark.parametrize(
    "env_name,expected",
    [
        ("qa-k1", "qa-k1"),
        (None, None),
        (destinations.ENV_PRODUCTION, None),
        (destinations.ENV_STAGE, None),
    ],
)
def test_picker_destination_keeps_an_explicit_name(monkeypatch, env_name, expected):
    """No --connect: the picker chooses the destination after defaults are built."""
    monkeypatch.delenv("YOKE_ENV", raising=False)
    defaults = onboard_interactive.wizard_defaults(
        _parsed(env_name, connect_url=None), env_name or "", "quick", None
    )
    assert defaults.private_connect_alias == expected


def test_global_env_reaches_a_picker_destination(monkeypatch):
    monkeypatch.setenv("YOKE_ENV", "qa-k1")
    defaults = onboard_interactive.wizard_defaults(
        _parsed(None, connect_url=None), "qa-k1", "quick", None
    )
    assert defaults.private_connect_alias == "qa-k1"


def test_local_setup_keeps_no_connection_name(monkeypatch):
    monkeypatch.delenv("YOKE_ENV", raising=False)
    defaults = onboard_interactive.wizard_defaults(
        _parsed("qa-a", connect_url=None), "local", "quick", destinations.DESTINATION_LOCAL
    )
    assert defaults.private_connect_alias is None


@pytest.mark.parametrize("alias", ["qa-a", None, destinations.ENV_PRODUCTION])
def test_agent_hosted_sign_in_saves_under_the_env_name(
    tmp_path: Path, monkeypatch, capsys, alias
):
    isolate_agent_setup(tmp_path, monkeypatch)
    drive = AgentDriver(capsys)
    started: list[str] = []

    def start(*_a, **_k):
        started.append("CODE-1")
        return PendingMachineAuthorization(
            platform_url=HOSTED,
            device_code="device-CODE-1",
            user_code="CODE-1",
            verification_uri=HOSTED + "/machine",
            verification_uri_complete=HOSTED + "/machine?code=CODE-1",
            expires_in=600,
            interval=5,
        )

    credential = HostedMachineCredential(api_url=ORG_URL, org="acme", token="fake-t")
    monkeypatch.setattr(hosted_machine_authorization, "start", start)
    monkeypatch.setattr(
        hosted_machine_authorization, "poll_once", lambda *_a, **_k: credential
    )
    monkeypatch.setattr(
        hosted_machine_authorization,
        "open_browser",
        lambda *_a: pytest.fail("agent mode never opens a browser"),
    )
    monkeypatch.setattr(yoke_token_verify, "verify", lambda *_a, **_k: VERIFIED)
    flags = ("--connect", HOSTED) + (("--env", alias) if alias else ())

    code, lines = drive("project.mode=machine-only", flags=flags)
    assert (code, [line["state"] for line in lines]) == (0, ["browser"]), lines
    code, lines = drive()
    assert (code, lines[-1]["key"]) == (0, "github.machine"), lines

    expected = "qa-a" if alias == "qa-a" else "acme"
    saved = machine_config.active_connection()
    assert (saved["env"], saved["api_url"]) == (expected, ORG_URL)
    assert set(machine_config.load_config()["connections"]) == {expected}
    assert started == ["CODE-1"]


@pytest.mark.parametrize("alias", ["qa-k1", None])
def test_agent_picker_hosted_sign_in_saves_the_env_name_apply_uses(
    tmp_path: Path, monkeypatch, capsys, alias
):
    from runtime.api.cli.setup_agent_approvals_test_support import Server

    isolate_agent_setup(tmp_path, monkeypatch)
    drive = AgentDriver(capsys)
    approvals = Server()
    monkeypatch.setattr(hosted_machine_authorization, "start", approvals.start)
    monkeypatch.setattr(hosted_machine_authorization, "poll_once", approvals.poll_once)
    monkeypatch.setattr(yoke_token_verify, "verify", lambda *_a, **_k: VERIFIED)
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )

    flags = ("--env", alias) if alias else ()
    assert drive("project.mode=machine-only", flags=flags)[0] == 0
    code, steps = drive("connect.destination=hosted")
    assert (code, steps[-1]["state"]) == (0, "browser"), steps
    approvals.polls = [
        HostedMachineCredential(api_url=ORG_URL, org="upyoke", token="fake-t")
    ]
    code, steps = drive()
    assert (code, steps[-1]["key"]) == (0, "github.machine"), steps

    saved = machine_config.active_connection()
    expected = alias or "upyoke"
    assert (saved["env"], saved["api_url"]) == (expected, ORG_URL)
    assert set(machine_config.load_config()["connections"]) == {expected}
    # Apply registers through the run's approved connection; it must be the
    # connection the sign-in saved.
    from runtime.api.cli.setup_agent_approvals_test_support import _saved
    from yoke_cli.config.setup_run_facts import CONNECTION

    fact = _saved()["facts"][CONNECTION]
    assert (fact["env_name"], fact["api_url"]) == (expected, ORG_URL)


def _second_sign_in(server, monkeypatch):
    """Save qa-a, then approve a new credential the server issued for qa-b."""
    server.save("qa-a", PROD_TOKEN)
    server.active = ACME_TOKEN
    server.revoked.add(PROD_TOKEN)
    server.check_path(secret_files.secret_path_no_create("qa-b", "token"))
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )
    return HostedMachineCredential(api_url=URL, org="acme", token=ACME_TOKEN)


def _assert_both_names_repaired(server):
    names = set(machine_config.load_config(server.config)["connections"])
    assert names == {"qa-a", "qa-b"}
    assert server.token("qa-a") == server.token("qa-b") == ACME_TOKEN


def test_screen_second_sign_in_under_a_new_name_repairs_the_first(
    registration_server, monkeypatch
):
    server = registration_server
    credential = _second_sign_in(server, monkeypatch)
    monkeypatch.setattr(hosted_machine_authorization, "complete", lambda *_a, **_k: credential)
    monkeypatch.setattr(hosted.yoke_token_verify, "verify", lambda *_: {"ok": True})
    captured = {}
    shell = SimpleNamespace(
        result=SimpleNamespace(config_path=server.config),
        _private_connect_alias="qa-b",
        _run_checking=lambda **kw: captured.update(kw),
        _approval_detail_lines=lambda *_a: [],
        _approval_copy_targets=lambda _p: (),
        _approval_human=lambda _p: None,
    )
    hosted.HostedMachineConnectFlow._poll_hosted_machine_authorization(
        shell, SimpleNamespace(self_host=False), ""
    )
    stored = captured["work"]()
    assert stored.env_name == "qa-b"
    _assert_both_names_repaired(server)


def test_agent_second_sign_in_under_a_new_name_repairs_the_first(
    registration_server, monkeypatch
):
    server = registration_server
    credential = _second_sign_in(server, monkeypatch)
    monkeypatch.setattr(
        setup_agent_approvals.hosted_machine_authorization, "poll_once", lambda _: credential
    )
    monkeypatch.setattr(
        setup_agent_approvals.yoke_token_verify, "verify", lambda *_: {"ok": True}
    )
    accepted = []

    class AgentShell(setup_agent_approvals.AgentApprovals):
        _private_connect_alias = "qa-b"

        def __init__(self):
            self.result = SimpleNamespace(
                config_path=server.config, destination=destinations.DESTINATION_HOSTED
            )
            self._answers = SimpleNamespace(
                pending_approval={"kind": "machine", "device_code": "approved"},
                keep_pending_approval=lambda value: None,
            )
            self._run_facts = SimpleNamespace(record=lambda *_: None)

        def _goto_hosted_machine_error(self, message):
            pytest.fail(f"Agent approval failed: {message}")

        def _goto_yoke_verify_success(self, verification):
            accepted.append(verification)

    shell = AgentShell()
    shell._poll_hosted_machine_authorization(
        SimpleNamespace(device_code="approved", self_host=False), ""
    )
    assert shell.result.env_name == "qa-b" and accepted
    _assert_both_names_repaired(server)


def test_invite_code_saves_under_the_env_name_and_repairs(
    registration_server, monkeypatch
):
    from runtime.api.cli.setup_agent_test_support import run_checks_inline

    server = registration_server
    credential = _second_sign_in(server, monkeypatch)
    monkeypatch.setattr(
        admission.teammate_invite_redemption, "redeem", lambda *_a, **_k: credential
    )
    monkeypatch.setattr(admission.yoke_token_verify, "verify", lambda *_: {"ok": True})
    monkeypatch.setattr(admission.authorization, "_machine_identity", lambda: {})
    accepted = []
    shell = SimpleNamespace(
        result=SimpleNamespace(api_url=URL, config_path=server.config, destination="server"),
        _run_facts=SimpleNamespace(record=lambda *_: None),
        _private_connect_alias="qa-b",
        _goto_yoke_verify_success=accepted.append,
        _goto_invite_error=lambda error: pytest.fail(f"invite failed: {error}"),
        _run_checking=None,
    )
    run_checks_inline(monkeypatch, shell)
    admission.MachineAdmissionChoiceFlow._redeem_invite_code(shell, "fake-invite")
    assert shell.result.env_name == "qa-b" and accepted
    _assert_both_names_repaired(server)
