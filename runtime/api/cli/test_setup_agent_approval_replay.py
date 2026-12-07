"""A resumed agent setup keeps the hosted approval the person already gave.

Each call replays the run's saved answers before it reaches the pending
approval. Neither the ``--connect`` preset nor a saved ``back`` answer may
start a fresh browser code in place of the approved one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.api.cli.setup_agent_approvals_test_support import (
    TOKEN,
    VERIFIED,
    Server,
    _only_browser,
    _saved,
)
from runtime.api.cli.setup_agent_test_support import AgentDriver, isolate_agent_setup
from yoke_cli.config import (
    hosted_machine_authorization,
    team_server_authorization,
    yoke_token_verify,
)
from yoke_contracts.machine_authorization import HostedMachineCredential
from yoke_contracts.onboard_destinations import hosted_environment_for_url, is_hosted_url

pytest.importorskip("textual")

CREDENTIAL = HostedMachineCredential(
    api_url="https://app.upyoke.com/api/orgs/acme", org="acme", token=TOKEN
)


@pytest.fixture
def server(monkeypatch) -> Server:
    fake = Server()
    monkeypatch.setattr(hosted_machine_authorization, "start", fake.start)
    monkeypatch.setattr(hosted_machine_authorization, "poll_once", fake.poll_once)
    monkeypatch.setattr(
        hosted_machine_authorization,
        "open_browser",
        lambda *_a: pytest.fail("agent mode never opens a browser"),
    )
    monkeypatch.setattr(yoke_token_verify, "verify", lambda *_a, **_k: VERIFIED)
    return fake


@pytest.fixture
def drive(tmp_path: Path, monkeypatch, capsys) -> AgentDriver:
    isolate_agent_setup(tmp_path, monkeypatch)
    return AgentDriver(capsys)


def _approved_rerun_continues(drive: AgentDriver, server: Server) -> None:
    server.polls = [CREDENTIAL]
    code, lines = drive()

    assert (code, lines[-1]["key"]) == (0, "github.machine"), lines
    assert server.started == ["CODE-1"]
    assert _saved()["pending_approval"] is None


@pytest.mark.parametrize("site", ["https://upyoke.com", "https://www.upyoke.com/"])
def test_the_public_site_url_selects_the_hosted_app(drive, server, site):
    browser = _only_browser(
        drive("project.mode=machine-only", flags=("--connect", site))
    )

    assert browser["human"]["user_code"] == "CODE-1"
    _approved_rerun_continues(drive, server)


def test_going_back_from_a_team_server_keeps_the_later_hosted_approval(
    drive, server, monkeypatch
):
    def not_yoke(url):
        raise RuntimeError(f"server_not_yoke: {url} answered HTTP 405")

    monkeypatch.setattr(team_server_authorization, "browser_sign_in_available", not_yoke)
    team = "https://yoke.example.invalid"
    drive("project.mode=machine-only", flags=("--connect", team))
    drive.walk((f"connect.team_server_url={team}", "connect.yoke_verify_error=back"))

    browser = _only_browser(drive("connect.destination=hosted"))

    assert browser["human"]["user_code"] == "CODE-1"
    _approved_rerun_continues(drive, server)


@pytest.mark.parametrize(
    "url", ["https://upyoke.com", "https://www.upyoke.com/", "HTTPS://UPYOKE.COM"]
)
def test_public_site_urls_are_the_hosted_production_app(url):
    assert is_hosted_url(url)
    assert hosted_environment_for_url(url) == "prod"


def test_other_upyoke_paths_are_not_the_hosted_app():
    assert not is_hosted_url("https://upyoke.com/docs")
    assert not is_hosted_url("https://api.upyoke.com")
