"""Read-only GitLab merge request lookup through the developer's glab sign-in."""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_cli.config import gitlab_merge_request_read as reader
from yoke_cli.config import gitlab_repository_selection as selection
from yoke_cli.config.gitlab_redaction import redact

SHA = "a" * 40
PIPELINE_SHA = "b" * 40
TOKEN = "glpat-AbCdEfGhIjKlMnOpQrSt"


def _detail(iid=7, source="lane", target="main", pipeline=True):
    return {
        "iid": iid,
        "web_url": f"https://host/-/merge_requests/{iid}",
        "state": "opened",
        "source_branch": source,
        "target_branch": target,
        "sha": SHA,
        "head_pipeline": (
            {"id": 91, "status": "success", "sha": PIPELINE_SHA,
             "web_url": "https://host/-/pipelines/91"}
            if pipeline else None
        ),
    }


class FakeGlab:
    """Answer each ``glab api`` call in order and record argv and env."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, tuple):
            return subprocess.CompletedProcess(argv, answer[0], "", answer[1])
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(argv, 0, text, "")


def _read(repository, fake, **kwargs):
    return reader.read_merge_request(
        repository, source_branch="lane", target_branch="main",
        runner=fake, environ=kwargs.pop("environ", {"HOME": "/home/dev"}),
    )


def test_gitlab_com_lookup_returns_typed_source_sha_target_and_pipeline():
    repository = selection.gitlab_repository("https://gitlab.com/acme/app.git")
    fake = FakeGlab([{"iid": 7}], _detail())

    request = _read(repository, fake)

    assert request == reader.GitLabMergeRequest(
        iid=7, web_url="https://host/-/merge_requests/7", state="opened",
        source_branch="lane", source_sha=SHA, target_branch="main",
        pipeline=reader.GitLabPipeline(
            id=91, status="success", sha=PIPELINE_SHA,
            web_url="https://host/-/pipelines/91",
        ),
    )
    (list_argv, list_kwargs), (detail_argv, _) = fake.calls
    assert list_argv[:4] == ["glab", "api", "--hostname", "gitlab.com"]
    assert list_argv[4] == (
        "projects/acme%2Fapp/merge_requests?source_branch=lane"
        "&target_branch=main&state=opened&per_page=2"
    )
    assert detail_argv == [
        "glab", "api", "--hostname", "gitlab.com",
        "projects/acme%2Fapp/merge_requests/7",
    ]
    assert list_kwargs["timeout"] == reader.GLAB_TIMEOUT_SECONDS


def test_nested_self_managed_repository_keeps_glab_login_and_ca_trust(monkeypatch):
    remote = "git@gitlab.corp.example:platform/team/sub/app.git"
    monkeypatch.setattr(
        selection.credentialed_git_command, "remote_url",
        lambda repo, name, push=False: remote,
    )
    repository = selection.selected_repository("/repo")
    assert repository == selection.GitLabRepository(
        "gitlab.corp.example", "platform/team/sub/app"
    )
    environ = {
        "HOME": "/home/dev",
        "GLAB_CONFIG_DIR": "/home/dev/.config/glab-cli",
        "SSL_CERT_FILE": "/etc/corp-ca.pem",
        "GITLAB_HOST": "gitlab.com",
        "GITLAB_TOKEN": TOKEN,
    }
    fake = FakeGlab([{"iid": 3}], _detail(iid=3, pipeline=False))

    request = _read(repository, fake, environ=environ)

    assert request.pipeline is None and request.source_sha == SHA
    argv, kwargs = fake.calls[0]
    assert argv[3] == "gitlab.corp.example"
    assert argv[4].startswith("projects/platform%2Fteam%2Fsub%2Fapp/merge_requests?")
    env = kwargs["env"]
    for key in ("HOME", "GLAB_CONFIG_DIR", "SSL_CERT_FILE", "GITLAB_TOKEN"):
        assert env[key] == environ[key]
    assert "GITLAB_HOST" not in env
    assert env["NO_PROMPT"] == "1"


@pytest.mark.parametrize(
    ("url", "host", "path"),
    [
        ("https://gl.corp:8443/g/sub/p", "gl.corp:8443", "g/sub/p"),
        ("ssh://git@gl.corp:2222/g/sub/p.git", "gl.corp", "g/sub/p"),
        ("git@GitLab.com:solo/project.git", "gitlab.com", "solo/project"),
    ],
)
def test_remote_forms_select_host_and_full_path(url, host, path):
    assert selection.gitlab_repository(url) == selection.GitLabRepository(host, path)


@pytest.mark.parametrize(
    "url",
    ["", "https://gitlab.com/only", "http://gitlab.com/a/b",
     "https://gitlab.com/a/../b", f"https://oauth2:{TOKEN}@gitlab.com/a"],
)
def test_unrecognised_remote_refuses_by_name_without_secrets(url):
    with pytest.raises(selection.GitLabMergeRequestError) as excinfo:
        selection.gitlab_repository(url)
    assert excinfo.value.reason == "repository_unrecognised"
    assert "git remote set-url origin" in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)


def test_missing_remote_is_a_named_selection_refusal(monkeypatch):
    monkeypatch.setattr(
        selection.credentialed_git_command, "remote_url", lambda *a, **k: ""
    )
    with pytest.raises(selection.GitLabMergeRequestError) as excinfo:
        selection.selected_repository("/repo")
    assert excinfo.value.reason == "repository_not_selected"
    assert "git remote add origin" in str(excinfo.value)


def test_fetch_and_push_naming_different_projects_is_ambiguous(monkeypatch):
    urls = {False: "https://gitlab.com/a/one.git", True: "git@gitlab.com:a/two.git"}
    monkeypatch.setattr(
        selection.credentialed_git_command, "remote_url",
        lambda repo, name, push=False: urls[push],
    )
    with pytest.raises(selection.GitLabMergeRequestError) as excinfo:
        selection.selected_repository("/repo")
    assert excinfo.value.reason == "repository_ambiguous"


@pytest.mark.parametrize(
    ("listed", "reason"),
    [([], "merge_request_not_found"),
     ([{"iid": 1}, {"iid": 2}], "merge_request_ambiguous")],
)
def test_missing_or_ambiguous_merge_request_refuses(listed, reason):
    repository = selection.GitLabRepository("gitlab.com", "acme/app")
    fake = FakeGlab(listed)
    with pytest.raises(reader.GitLabMergeRequestError) as excinfo:
        _read(repository, fake)
    assert excinfo.value.reason == reason
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    ("answer", "reason", "recovery"),
    [
        (FileNotFoundError("glab"), "glab_missing", "glab auth login --hostname h.example"),
        (subprocess.TimeoutExpired("glab", 30), "glab_timeout", "glab auth status"),
        ((1, f"glab: 401 Unauthorized (HTTP 401) PRIVATE-TOKEN: {TOKEN}"),
         "glab_not_signed_in", "glab auth login --hostname h.example"),
        ((1, "x509: certificate signed by unknown authority"),
         "gitlab_tls_untrusted", "glab config set ca_cert <CA file> --host h.example"),
        ((1, "glab: 404 Project Not Found (HTTP 404)"),
         "gitlab_project_unreadable", "Check the remote URL"),
        ((1, "glab: 500 boom"), "glab_failed", "glab auth status"),
        ("not json", "glab_response_invalid", "glab version"),
    ],
)
def test_glab_failures_name_reason_and_recovery_without_secrets(answer, reason, recovery):
    repository = selection.GitLabRepository("h.example", "g/sub/app")
    with pytest.raises(reader.GitLabMergeRequestError) as excinfo:
        _read(repository, FakeGlab(answer))
    message = str(excinfo.value)
    assert excinfo.value.reason == reason
    assert recovery in message
    assert TOKEN not in message


def test_detail_that_does_not_match_the_lookup_is_refused():
    repository = selection.GitLabRepository("gitlab.com", "acme/app")
    fake = FakeGlab([{"iid": 7}], _detail(source="other"))
    with pytest.raises(reader.GitLabMergeRequestError) as excinfo:
        _read(repository, fake)
    assert excinfo.value.reason == "glab_response_invalid"


def test_option_shaped_branch_never_reaches_glab():
    repository = selection.GitLabRepository("gitlab.com", "acme/app")
    fake = FakeGlab()
    with pytest.raises(reader.GitLabMergeRequestError) as excinfo:
        reader.read_merge_request(
            repository, source_branch="--paginate", target_branch="main",
            runner=fake, environ={},
        )
    assert excinfo.value.reason == "branch_invalid" and not fake.calls


def test_redact_removes_gitlab_tokens_headers_and_url_credentials():
    text = redact(
        f"{TOKEN} Authorization: Bearer xyz123 https://user:pw@gitlab.com/a"
    )
    assert TOKEN not in text and "xyz123" not in text and "user:pw" not in text
