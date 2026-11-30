"""A saved run keeps the plain ``git`` SSH login and no other login or secret."""

from __future__ import annotations

import json
import subprocess

import pytest

from runtime.api.cli.setup_agent_test_support import git_checkout
from yoke_cli.config import onboard_apply_report, project_clone_resume
from yoke_cli.config.onboard_apply_report_metadata import safe_remote_url

GITHUB = "https://github.com"


@pytest.mark.parametrize(
    "origin",
    ["ssh://git@gitlab.com/acme/widgets.git", "git@gitlab.com:acme/widgets.git"],
)
def test_a_saved_gitlab_origin_still_matches_on_resume(tmp_path, monkeypatch, origin):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    root = git_checkout(tmp_path / "widgets")
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", origin], check=True
    )
    writer = onboard_apply_report.ApplyReportWriter.start(
        {}, {"project_checkout": str(root), "project_remote_url": origin}
    )

    saved = json.loads(writer.path.read_text())["input_snapshot"]["project"]

    assert project_clone_resume.existing_clone_matches(
        root, saved["remote_url"], web_url=GITHUB
    )


@pytest.mark.parametrize(
    ("origin", "saved"),
    [
        ("ssh://FAKETOKEN@host/acme/w.git", "ssh://host/acme/w.git"),
        ("ssh://git%3AFAKEPW@host/acme/w.git", "ssh://host/acme/w.git"),
        ("ssh://%67it@host/acme/w.git", "ssh://host/acme/w.git"),
        ("ssh://git:FAKEPW@host/acme/w.git", "ssh://host/acme/w.git"),
        ("ssh://git:@host/acme/w.git", "ssh://host/acme/w.git"),
        ("ssh://git@host:2222/a/w.git?t=FAKEPW", "ssh://git@host:2222/a/w.git"),
        ("ssh://git@host/acme/w.git#FAKEPW", "ssh://git@host/acme/w.git"),
        ("https://git@host/acme/w.git", "https://host/acme/w.git"),
        ("https://FAKETOKEN@host/acme/w.git", "https://host/acme/w.git"),
        ("git@host:acme/w.git", "git@host:acme/w.git"),
    ],
)
def test_saved_origin_keeps_only_the_plain_git_login(origin, saved):
    assert safe_remote_url(origin) == saved


def test_a_saved_origin_with_a_bad_port_keeps_no_login():
    assert "FAKE" not in safe_remote_url("ssh://FAKETOKEN:FAKEPW@host:bad/acme/w.git")


@pytest.mark.parametrize(
    ("origin", "saved"),
    [
        ("FAKETOKEN@h:a/w.git", "h:a/w.git"),
        ("~FAKETOKEN@h:a/w.git", "h:a/w.git"),
        (".FAKETOKEN@h:a/w.git", "h:a/w.git"),
        ("Git@h:a/w.git", "h:a/w.git"),
        ("git:FAKEPW@h:a/w.git", "h:a/w.git"),
        ("git:FAKE@PW@h:a/w.git", "h:a/w.git"),
        ("git@h:a/w.git", "git@h:a/w.git"),
        ("h:a/w.git", "h:a/w.git"),
    ],
)
def test_saved_scp_origin_keeps_only_the_plain_git_login(origin, saved):
    assert safe_remote_url(origin) == saved


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\me@corp\a:b\origin.git",
        "C:/Users/me@corp/a:b/origin.git",
        r"\\server\me@corp:1\origin.git",
        "/srv/me@corp:1/origin.git",
        "../me@corp:1/origin.git",
        "~/me@corp:1/origin.git",
        "repos/me@corp:1/origin.git",
        "me@corp/origin.git",
        "/srv/a:b/origin.git",
    ],
)
def test_saved_local_path_is_unchanged(path):
    assert safe_remote_url(path) == path
