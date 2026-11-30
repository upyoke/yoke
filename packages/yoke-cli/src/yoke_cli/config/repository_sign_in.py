"""Pick the one sign-in a network Git command uses for its repository.

Every clone, fetch and push names a remote, and that remote's repository
decides which credential Git may present, in this order:

1. Yoke's stored GitHub App access, when this machine holds the App
   authorization *and* one of its App installations covers the repository.
   Reading a repository proves nothing, because GitHub serves every public
   one to the App token, yet refuses that token's push where the App is not
   installed. The token is never offered there.
2. ``gh auth git-credential`` for an HTTPS GitHub remote whose host the
   GitHub CLI is signed in to.
3. ``glab auth git-credential`` for an HTTPS remote whose host the GitLab CLI
   is signed in to.
4. Otherwise the developer's own Git configuration, untouched.

The provider helpers ride the command's own ``GIT_CONFIG_*`` entries behind a
URL-scoped empty reset, which clears every helper Git collected from system,
global and repository config for that origin. Nothing is written to any Git
config file, and Yoke stores no site token. Answers are cached per process
because one merge runs many Git commands against the same repository.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

SIGN_IN_YOKE_APP = "yoke-app"
SIGN_IN_GH = "gh"
SIGN_IN_GLAB = "glab"
SIGN_IN_OWN = "own"

PROVIDER_HELPERS = {
    SIGN_IN_GH: "!gh auth git-credential",
    SIGN_IN_GLAB: "!glab auth git-credential",
}
PROBE_TIMEOUT_SECONDS = 15

_signed_in: dict[tuple[str, str], tuple[bool, str]] = {}
_app_reach: dict[tuple[str, str], bool] = {}


class SignInUnreadable(RuntimeError):
    """Whether the App reaches a repository could not be read."""


@dataclass(frozen=True)
class SignIn:
    """The credential one Git command against one repository will carry."""

    kind: str
    url: str = ""
    host: str = ""
    token: str = ""
    note: str = ""

    def helper_entries(self) -> tuple[str, ...]:
        """``GIT_CONFIG_*`` entries isolating the selected provider helper."""
        helper = PROVIDER_HELPERS.get(self.kind)
        if not helper:
            return ()
        origin = f"https://{self.host}"
        return (f"credential.{origin}.helper=", f"credential.{origin}.helper={helper}")


def host_of(url: str) -> str:
    """The lower-case host a remote URL names; empty when it names none."""
    raw = str(url or "").strip()
    if "://" not in raw:
        user_host, separator, _path = raw.partition(":")
        if separator and "@" in user_host and "/" not in user_host:
            return user_host.rsplit("@", 1)[-1].lower()
        return ""
    return (urllib.parse.urlsplit(raw).hostname or "").lower()


def repository_path(url: str) -> str:
    """``owner/name`` (or ``group/…/name``) from a remote URL, without ``.git``."""
    raw = str(url or "").strip()
    if "://" in raw:
        path = urllib.parse.urlsplit(raw).path
    else:
        path = raw.partition(":")[2]
    path = path.strip("/")
    return path[:-4] if path.endswith(".git") else path


def configured_api_url() -> str:
    """The machine's GitHub API origin, ``https://api.github.com`` by default."""
    from yoke_contracts.machine_config import reader as machine_config

    try:
        github = machine_config.github_config(None)
    except machine_config.MachineConfigError:
        github = {}
    return str((github or {}).get("api_url") or "https://api.github.com")


def provider_signed_in(tool: str, host: str) -> tuple[bool, str]:
    """Whether ``gh``/``glab`` is signed in to ``host``, with the reason if not."""
    key = (tool, host)
    if key in _signed_in:
        return _signed_in[key]
    if not host or shutil.which(tool) is None:
        answer = (False, f"{tool} is not installed")
    else:
        try:
            status = subprocess.run(
                [tool, "auth", "status", "--hostname", host],
                capture_output=True,
                text=True,
                timeout=PROBE_TIMEOUT_SECONDS,
                check=False,
            )
            answer = (
                (True, "")
                if status.returncode == 0
                else (False, f"{tool} is not signed in to {host}")
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            answer = (False, f"`{tool} auth status --hostname {host}` failed: {exc}")
    _signed_in[key] = answer
    return answer


def app_reaches(api_url: str, repository: str, token: str) -> bool:
    """Whether an App installation the user can reach covers ``repository``.

    The repository read only resolves its current id and owner (a renamed
    remote still matches); 403 or 404 there means the App cannot see it. The
    installation list decides coverage. An unreadable answer raises, so an
    outage never silently moves a repository off the App.
    """
    from yoke_cli.config import github_app_user_api as user_api

    key = (api_url, repository.casefold())
    if key in _app_reach:
        return _app_reach[key]
    request = urllib.request.Request(
        f"{api_url.rstrip('/')}/repos/{repository}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "yoke-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT_SECONDS) as response:
            described = json.load(response)
        reaches = user_api.installation_covers(
            api_url=api_url,
            access_token=token,
            repository_id=described["id"],
            owner_id=described["owner"]["id"],
        )
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 404):
            raise SignInUnreadable(
                f"GitHub answered HTTP {exc.code} when Yoke checked whether its App "
                f"can reach {repository}"
            ) from exc
        reaches = False
    except (OSError, ValueError, KeyError, TypeError, user_api.GitHubAppUserApiError) as exc:
        raise SignInUnreadable(
            f"Yoke could not check whether its GitHub App covers {repository}: {exc}"
        ) from exc
    _app_reach[key] = reaches
    return reaches


def select(
    url: str,
    *,
    is_github: bool,
    app_token: Callable[[], str] | None,
    api_url: str = "",
) -> SignIn:
    """The sign-in for ``url``.

    ``app_token`` reads the stored App user token; it returns empty when this
    machine holds no App authorization and raises when a stored one fails.
    """
    host = host_of(url)
    notes: list[str] = []
    token = app_token() if is_github and app_token is not None else ""
    if token:
        if app_reaches(api_url, repository_path(url), token):
            return SignIn(SIGN_IN_YOKE_APP, url, host, token=token)
        notes.append("the Yoke GitHub App does not reach this repository")
    if str(url).startswith("https://") and host:
        tools = (SIGN_IN_GH,) if is_github else (SIGN_IN_GH, SIGN_IN_GLAB)
        for tool in tools:
            signed_in, reason = provider_signed_in(tool, host)
            if signed_in:
                return SignIn(tool, url, host)
            notes.append(reason)
    return SignIn(SIGN_IN_OWN, url, host, note="; ".join(note for note in notes if note))


def reset_cache() -> None:
    """Forget cached answers (tests, and a sign-in the person just changed)."""
    _signed_in.clear()
    _app_reach.clear()


__all__ = [
    "PROVIDER_HELPERS",
    "SIGN_IN_GH",
    "SIGN_IN_GLAB",
    "SIGN_IN_OWN",
    "SIGN_IN_YOKE_APP",
    "SignIn",
    "SignInUnreadable",
    "app_reaches",
    "configured_api_url",
    "host_of",
    "provider_signed_in",
    "repository_path",
    "reset_cache",
    "select",
]
