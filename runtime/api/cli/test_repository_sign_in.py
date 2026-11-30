"""Each repository gets exactly one sign-in, carried on the command alone."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from yoke_contracts.testing.real_home_isolation import set_home

from yoke_cli.config import credentialed_git as cg
from yoke_cli.config import repository_sign_in as sign_in

GITHUB = "https://github.com/acme/widgets.git"
GITLAB = "https://gitlab.com/acme/group/widgets.git"
# The suite stubs both probes off the network; the trace test needs the real one.
REAL_PROVIDER_SIGNED_IN = sign_in.provider_signed_in


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    sign_in.reset_cache()
    home = tmp_path / "home"
    home.mkdir()
    set_home(monkeypatch, home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home / "yoke"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key in ("YOKE_MACHINE_CONFIG_FILE", "YOKE_ENV", "GH_TOKEN", "GITLAB_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cg, "configured_web_url", lambda: "https://github.com")
    yield home
    sign_in.reset_cache()


def _signed_in(monkeypatch, *signed):
    monkeypatch.setattr(
        sign_in,
        "provider_signed_in",
        lambda tool, host: ((tool, host) in signed, f"{tool} is not signed in to {host}"),
    )


def _entries(env):
    return [
        (env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"])
        for i in range(int(env["GIT_CONFIG_COUNT"]))
    ]


def test_the_app_is_used_only_where_it_reaches_the_repository(monkeypatch):
    monkeypatch.setattr(cg, "resolve_token", lambda _url: "app-token")
    monkeypatch.setattr(sign_in, "app_reaches", lambda _api, repo, _t: repo == "acme/widgets")
    _signed_in(monkeypatch, ("gh", "github.com"))
    with cg.git_environment(["push", GITHUB, "main"]) as env:
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert any("extraheader" in key and value for key, value in _entries(env))
    other = "https://github.com/acme/unbound.git"
    with cg.git_environment(["push", other, "main"]) as env:
        assert ("credential.https://github.com.helper", "!gh auth git-credential") in _entries(env)
        assert not any("extraheader" in key and value for key, value in _entries(env))


def test_gh_then_glab_then_own_config(monkeypatch):
    monkeypatch.setattr(cg, "resolve_token", lambda _url: (_ for _ in ()).throw(cg.CredentialedGitError("none")))
    _signed_in(monkeypatch, ("glab", "gitlab.com"))
    selected = sign_in.select(GITLAB, is_github=False, app_token=None)
    assert selected.kind == sign_in.SIGN_IN_GLAB
    assert selected.helper_entries() == (
        "credential.https://gitlab.com.helper=",
        "credential.https://gitlab.com.helper=!glab auth git-credential",
    )
    own = sign_in.select(GITHUB, is_github=True, app_token=lambda: "")
    assert own.kind == sign_in.SIGN_IN_OWN and own.helper_entries() == ()
    assert "gh is not signed in to github.com" in own.note
    ssh = sign_in.select("git@gitlab.com:acme/widgets.git", is_github=False, app_token=None)
    assert ssh.kind == sign_in.SIGN_IN_OWN


def test_an_unreadable_app_reach_refuses_instead_of_switching(monkeypatch):
    monkeypatch.setattr(cg, "resolve_token", lambda _url: "app-token")

    def unreadable(*_args):
        raise sign_in.SignInUnreadable("GitHub answered HTTP 502")

    monkeypatch.setattr(sign_in, "app_reaches", unreadable)
    result = cg.run(["push", GITHUB, "main"])
    assert result.returncode == cg.REFUSAL_EXIT_CODE
    assert "HTTP 502" in result.stderr and "Do not reconnect" in result.stderr


def test_a_failed_provider_sign_in_names_its_own_recovery(monkeypatch):
    monkeypatch.setattr(cg, "resolve_token", lambda _url: "")
    _signed_in(monkeypatch, ("gh", "github.com"))
    monkeypatch.setattr(
        cg, "_run_own_credentials",
        lambda argv, *_a: subprocess.CompletedProcess(argv, 128, "", "denied"),
    )
    result = cg.run(["push", GITHUB, "main"])
    assert "`gh auth git-credential`" in result.stderr
    assert "gh auth login" in result.stderr


def _fake_tool(bin_dir: Path, name: str, log: Path, host: str) -> None:
    """A shell script Git's own ``sh`` runs on every OS: LF lines, ``/`` paths."""
    script = bin_dir / name
    script.write_text(
        "#!/bin/sh\n"
        f'echo "{name} $*" >> "{log.as_posix()}"\n'
        f'if [ "$1 $2" = "auth status" ]; then [ "$4" = "{host}" ]; exit $?; fi\n'
        'if [ "$3" = "get" ]; then echo username=x-token; echo password=fixture; fi\n',
        newline="\n",
    )
    script.chmod(0o755)


@pytest.mark.parametrize(
    "url,host,tool",
    [(GITHUB, "github.com", "gh"), (GITLAB, "gitlab.com", "glab")],
)
def test_git_trace_shows_only_the_selected_helper(
    tmp_path, monkeypatch, isolated, url, host, tool
):
    monkeypatch.setattr(cg, "resolve_token", lambda _url: "")
    if os.name == "nt":
        # Windows starts only real executables by name, so the script fakes
        # cannot answer the sign-in probe. Git's sh still runs them as helpers.
        _signed_in(monkeypatch, (tool, host))
    else:
        monkeypatch.setattr(sign_in, "provider_signed_in", REAL_PROVIDER_SIGNED_IN)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name, signed_host in (("gh", "github.com"), ("glab", "gitlab.com")):
        _fake_tool(bin_dir, name, log, signed_host)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    decoy = tmp_path / "decoy.log"
    global_config = tmp_path / "gitconfig"
    # A backslash in a Git config value is an escape, so the path uses slashes.
    marker = decoy.as_posix()
    global_config.write_text(
        f"[credential]\n\thelper = \"!echo decoy >> '{marker}'; true\"\n"
        f"[credential \"https://{host}\"]\n\thelper = \"!echo scoped >> '{marker}'; true\"\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    with cg.git_environment(["fetch", url]) as env:
        env = {**env, "GIT_TRACE": "1"}
        filled = subprocess.run(
            ["git", "credential", "fill"],
            input=f"protocol=https\nhost={host}\n\n",
            capture_output=True, text=True, env=env,
        )
    assert filled.returncode == 0, filled.stderr
    assert "password=fixture" in filled.stdout
    assert f"{tool} auth git-credential" in filled.stderr
    assert not decoy.exists()
    calls = log.read_text().splitlines()
    assert f"{tool} auth git-credential get" in calls
    assert not any(line.split()[0] != tool for line in calls if "git-credential" in line)
