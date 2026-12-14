"""Disposable config and strict fake HTTP for registration and credential repair."""

from __future__ import annotations

import io
import json
import socket
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_cli.config import (
    credential_repair,
    onboard_apply_runtime,
    setup_agent_approvals,
    writer,
)
from yoke_cli.config import onboard_wizard_flow_machine_admission as admission
from yoke_cli.transport import https
from yoke_contracts.machine_authorization import HostedMachineCredential
from yoke_contracts.machine_config import reader, schema, secret_files
from yoke_contracts.onboard_destinations import DESTINATION_SERVER

URL = "http://127.0.0.1:38221"
PROD_TOKEN = "fake-prod-before-approval"
ACME_TOKEN = "fake-approved-acme"


class FakeResponse(io.BytesIO):
    status = 200

    def __init__(self, request, payload):
        super().__init__(json.dumps(payload).encode())
        self.url = request.full_url
        self.headers = Message()

    def geturl(self):
        return self.url


class RegistrationServer:
    def __init__(self, config: Path) -> None:
        self.config = config
        self.errors: list[str] = []
        self.revoked: set[str] = set()
        self.unverified: set[str] = set()
        self.active: str = PROD_TOKEN
        self.registrations: list[str] = []
        self.refuse_registration = False

    def save(self, name: str, token: str, *, url: str = URL) -> Path:
        self.check_path(secret_files.secret_path_no_create(name, "token"))
        result = writer.set_connection(
            name, transport="https", api_url=url, token=token, path=self.config
        )
        return Path(result["connection"]["credential_source"]["path"])

    def check_path(self, path: Path) -> None:
        print(f"Fixture path -> {path.resolve()}")
        assert path.resolve().is_relative_to(self.config.parent)

    def path(self, name: str) -> Path:
        entry = reader.active_connection(self.config, explicit_env=name)
        path = Path(entry["credential_source"]["path"])
        assert path.resolve().is_relative_to(self.config.parent)
        return path

    def token(self, name: str) -> str:
        return secret_files.read_secret_file(self.path(name), "token")

    def unexpected(self, message: str):
        self.errors.append(message)
        raise AssertionError(message)

    def open(self, request, **_kwargs):
        token = request.get_header("Authorization", "").removeprefix("Bearer ")
        route = (request.get_method(), request.full_url)
        if route == ("POST", URL + "/v1/functions/call"):
            envelope = json.loads(request.data)
            if envelope.get("function") != "machine.register":
                self.unexpected("Unexpected function call")
            self.registrations.append(token)
            if self.refuse_registration or token in self.revoked:
                return FakeResponse(
                    request,
                    {
                        "success": False,
                        "function": "machine.register",
                        "version": "v1",
                        "error": {
                            "code": "authentication_revoked",
                            "message": "fake refusal",
                        },
                    },
                )
            if token != self.active:
                self.unexpected("Unknown credential used for registration")
            self.revoked.add(token)
            self.active = f"fake-registered-{len(self.registrations)}"
            return FakeResponse(
                request,
                {
                    "success": True,
                    "function": "machine.register",
                    "version": "v1",
                    "result": {
                        "machine": {"name": "Fake"},
                        "credential": {"token": self.active},
                    },
                },
            )
        if route == ("GET", URL + "/v1/auth/identity"):
            if token in self.unverified:
                self._deny(request, "unknown_token")
            if token in self.revoked:
                self._deny(request, "authentication_revoked")
            if token not in {self.active, "fake-working"}:
                self.unexpected("Unknown credential used for identity")
            return FakeResponse(request, {"actor": {"label": "Fake operator"}})
        self.unexpected("Unexpected HTTP method or endpoint")

    @staticmethod
    def _deny(request, code: str) -> None:
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "fake refusal",
            Message(),
            io.BytesIO(json.dumps({"error": {"code": code}}).encode()),
        )


@pytest.fixture
def registration_server(tmp_path, monkeypatch, isolate_credential_repair):
    for name in ("YOKE_MACHINE_CONFIG_FILE", "YOKE_ENV"):
        monkeypatch.delenv(name, raising=False)
    paths = {
        "HOME": "user",
        "USERPROFILE": "user",
        "YOKE_HOME": "yoke",
        "YOKE_MACHINE_HOME": "machine",
        "XDG_CONFIG_HOME": "config",
        "XDG_CACHE_HOME": "cache",
        "APPDATA": "config",
        "LOCALAPPDATA": "cache",
        "TMP": "temp",
        "TEMP": "temp",
        "TMPDIR": "temp",
    }
    for name, folder in paths.items():
        path = (tmp_path / folder).resolve()
        print(f"{name} -> {path}")
        assert path.is_relative_to(tmp_path.resolve())
        path.mkdir(exist_ok=True)
        monkeypatch.setenv(name, str(path))
    monkeypatch.chdir(tmp_path)
    config = reader.config_path().resolve()
    secrets = (reader.yoke_home() / schema.SECRETS_DIR_NAME).resolve()
    print(f"Machine config -> {config}")
    print(f"Machine secrets -> {secrets}")
    assert config.is_relative_to(tmp_path.resolve())
    assert secrets.is_relative_to(config.parent)
    server = RegistrationServer(config)

    def unexpected_network(*_args, **_kwargs):
        server.unexpected("Unexpected real network access")

    monkeypatch.setattr(socket.socket, "connect", unexpected_network)
    monkeypatch.setattr(socket.socket, "connect_ex", unexpected_network)
    monkeypatch.setattr(socket.socket, "sendto", unexpected_network)
    monkeypatch.setattr(socket, "getaddrinfo", unexpected_network)
    monkeypatch.setattr(urllib.request, "urlopen", server.open)
    monkeypatch.setattr(https, "open_no_redirect", server.open)
    if isolate_credential_repair is not None:
        monkeypatch.setattr(
            credential_repair, "repair_after_rotation", isolate_credential_repair
        )
    yield server
    assert server.errors == []


#: What ``yoke init --local`` leaves on the Apply report for a local destination.
LOCAL_INIT_REGISTRY = {"machine_id": "local-machine", "registered": True}


@pytest.fixture
def apply_registry(registration_server, monkeypatch):
    runtime = onboard_apply_runtime

    def no_op(*_args, **_kwargs):
        return None

    for step in ("setup_directories", "setup_wsl", "setup_browser"):
        monkeypatch.setattr(runtime.onboard_machine_setup, step, no_op)
    for step in (
        runtime.onboard_session_relay,
        runtime.onboard_skill_agents,
        runtime.onboard_hook_resident,
    ):
        monkeypatch.setattr(step, "apply", no_op)
    monkeypatch.setattr(
        runtime.harness_posture_install,
        "apply_reported",
        lambda **_: SimpleNamespace(failed=False, payload=dict),
    )

    def apply(*, environment="acme", local=False):
        report = {
            "mode": "quick",
            "applied": True,
            "config_path": str(registration_server.config),
            "plan": {"steps": []},
            "identity": {},
            "next_steps": [],
            **({"machine_registry": dict(LOCAL_INIT_REGISTRY)} if local else {}),
        }
        runtime.apply(
            config_path=registration_server.config,
            reuse={},
            progress=None,
            report=report,
            local_destination=local,
            environment=environment,
        )
        return report

    return apply


def saved_approval(server, monkeypatch, *, screen):
    monkeypatch.setattr(
        admission.setup_release_start, "follow_after_sign_in", lambda _: None
    )
    server.active = ACME_TOKEN
    server.revoked.add(PROD_TOKEN)
    credential = HostedMachineCredential(api_url=URL, org="acme", token=ACME_TOKEN)
    server.check_path(secret_files.secret_path_no_create("acme", "token"))
    if screen:
        return admission.save_machine_credential(credential, {}, server.config)

    class AgentShell(setup_agent_approvals.AgentApprovals):
        _private_connect_alias = None

        def __init__(self):
            self.result = SimpleNamespace(
                config_path=server.config, destination=DESTINATION_SERVER
            )
            self._answers = SimpleNamespace(
                pending_approval={"kind": "machine", "device_code": "approved"},
                keep_pending_approval=self.keep_approval,
            )
            self._run_facts = SimpleNamespace(record=lambda *_: None)

        def keep_approval(self, value):
            self._answers.pending_approval = value

        def _goto_hosted_machine_error(self, message):
            pytest.fail(f"Agent approval failed: {message}")

        def _goto_yoke_verify_success(self, _verification):
            pass

    monkeypatch.setattr(
        setup_agent_approvals.hosted_machine_authorization,
        "poll_once",
        lambda _: credential,
    )
    monkeypatch.setattr(
        setup_agent_approvals.yoke_token_verify, "verify", lambda *_: {"ok": True}
    )
    shell = AgentShell()
    shell._poll_hosted_machine_authorization(
        SimpleNamespace(device_code="approved", self_host=False), ""
    )
    assert shell._answers.pending_approval is None
    assert shell.result.token_file
    return shell.result
