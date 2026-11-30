"""App sign-in needs installation coverage; a readable public repository is not it."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse

import pytest

from yoke_cli.config import github_app_user_api as user_api
from yoke_cli.config import repository_sign_in as sign_in

API = "https://api.github.com"
OWNER_ID = 70
# The suite stubs the probe off the network; these tests exercise the real one.
REAL_APP_REACHES = sign_in.app_reaches


class _Response(io.BytesIO):
    def __init__(self, url: str, payload: object) -> None:
        super().__init__(json.dumps(payload).encode())
        self.url = url
        self.headers = {}

    def geturl(self) -> str:
        return self.url


def _installation(number: int, *, owner: int = OWNER_ID, selection: str = "selected", suspended=None):
    return {
        "id": number, "app_id": 5, "app_slug": "yoke-app",
        "account": {"id": owner, "login": f"owner-{owner}", "type": "Organization"},
        "repository_selection": selection, "suspended_at": suspended,
        "permissions": {"contents": "write"},
    }


@pytest.fixture
def github(monkeypatch):
    """Serve a public repository (id 9) that every token can read."""
    state = {
        "repository": {"id": 9, "private": False, "owner": {"id": OWNER_ID}},
        "installations": [], "covered": {}, "errors": {}, "calls": [],
    }

    def serve(request, timeout=None):
        path = urllib.parse.urlsplit(request.full_url).path
        state["calls"].append(path)
        if path in state["errors"]:
            raise urllib.error.HTTPError(
                request.full_url, state["errors"][path], "refused", {}, io.BytesIO(b"{}")
            )
        if path.startswith("/repos/"):
            payload = state["repository"]
        elif path == "/user/installations":
            payload = {"installations": state["installations"]}
        else:
            number = int(path.split("/")[3])
            payload = {"repositories": [{"id": i} for i in state["covered"].get(number, ())]}
        return _Response(request.full_url, payload)

    sign_in.reset_cache()
    monkeypatch.setattr(sign_in, "app_reaches", REAL_APP_REACHES)
    monkeypatch.setattr("urllib.request.urlopen", serve)
    monkeypatch.setattr(user_api, "_urlopen", serve)
    yield state
    sign_in.reset_cache()


def _reaches(repository: str = "acme/widgets") -> bool:
    return sign_in.app_reaches(API, repository, "app-token")


def test_a_readable_public_repository_outside_the_installation_uses_gh(github, monkeypatch):
    github["installations"] = [_installation(1)]
    github["covered"] = {1: [8]}
    monkeypatch.setattr(sign_in, "provider_signed_in", lambda tool, _host: (tool == "gh", ""))
    selected = sign_in.select(
        "https://github.com/acme/widgets.git",
        is_github=True, app_token=lambda: "app-token", api_url=API,
    )
    assert "/repos/acme/widgets" in github["calls"]
    assert selected.kind == sign_in.SIGN_IN_GH and selected.token == ""


@pytest.mark.parametrize("private", [False, True])
def test_a_listed_repository_is_covered_by_id(github, private):
    github["repository"]["private"] = private
    github["installations"] = [_installation(1)]
    github["covered"] = {1: [8, 9]}
    assert _reaches("acme/name-before-the-rename") is True
    calls = len(github["calls"])
    assert _reaches("acme/name-before-the-rename") is True
    assert len(github["calls"]) == calls


def test_an_installation_on_every_owner_repository_needs_no_listing(github):
    github["installations"] = [_installation(1, selection="all")]
    assert _reaches() is True
    assert github["calls"] == ["/repos/acme/widgets", "/user/installations"]


@pytest.mark.parametrize(
    "installation",
    [
        _installation(1, owner=OWNER_ID + 1, selection="all"),
        _installation(1, selection="all", suspended="2026-01-01T00:00:00Z"),
    ],
)
def test_another_owners_or_a_suspended_installation_covers_nothing(github, installation):
    github["installations"] = [installation]
    assert _reaches() is False


def test_no_installation_or_no_visibility_is_not_coverage(github):
    assert _reaches() is False
    github["errors"] = {"/repos/acme/hidden": 404}
    assert _reaches("acme/hidden") is False


@pytest.mark.parametrize(
    "path", ["/repos/acme/widgets", "/user/installations", "/user/installations/1/repositories"]
)
def test_an_unreadable_answer_refuses_and_is_not_remembered(github, path):
    github["installations"] = [_installation(1)]
    github["covered"] = {1: [9]}
    github["errors"] = {path: 502}
    with pytest.raises(sign_in.SignInUnreadable, match="502"):
        _reaches()
    github["errors"] = {}
    assert _reaches() is True


def test_a_malformed_repository_answer_refuses(github):
    github["repository"] = {"id": 9}
    with pytest.raises(sign_in.SignInUnreadable, match="acme/widgets"):
        _reaches()
