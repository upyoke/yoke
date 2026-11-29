"""Read whether a repository's target branch takes a direct push.

The read uses the repository's own sign-in (see
:mod:`yoke_cli.config.repository_sign_in`), so it sees exactly what the push
would. Each answer is one of:

* ``review``: the branch policy requires a pull or merge request;
* ``direct``: the policy is readable and allows a push, or there is no
  remote to ask;
* ``unreadable``: no sign-in can read the policy, or the read failed. The
  route then tries a direct push, safely, and the host decides.

GitHub: a ``pull_request`` rule among the rules active on the branch
(``GET /repos/{repo}/rules/branches/{branch}``, readable by non-admins), or
the branch's ``protected`` bit with no readable rule explaining it (classic
protection, whose details answer 404 to non-admins). GitLab: a protected
branch nobody may push to (``GET /projects/:id/protected_branches/:name``).
Nothing is remembered between merges.
"""

from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from yoke_cli.config import repository_sign_in as sign_in

REVIEW = "review"
DIRECT = "direct"
UNREADABLE = "unreadable"
_NOT_FOUND = object()


def _answer(route: str, reason: str, kind: str = "") -> dict[str, str]:
    return {"route": route, "reason": reason, "sign_in": kind}


def _app_get(api_url: str, path: str, token: str) -> Any:
    request = urllib.request.Request(
        f"{api_url.rstrip('/')}/{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "yoke-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=sign_in.PROBE_TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return _NOT_FOUND
        raise RuntimeError(f"GitHub answered HTTP {exc.code} for {path}") from exc


def _cli_get(tool: str, host: str, path: str) -> Any:
    result = subprocess.run(
        [tool, "api", "--hostname", host, path],
        capture_output=True,
        text=True,
        timeout=sign_in.PROBE_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        if "404" in detail:
            return _NOT_FOUND
        raise RuntimeError(f"`{tool} api {path}` failed: {detail}")
    return json.loads(result.stdout or "null")


def github_route(get, repository: str, branch: str) -> tuple[str, str]:
    """Route for a GitHub branch, given a ``get(path)`` reader."""
    quoted = urllib.parse.quote(branch, safe="")
    rules = get(f"repos/{repository}/rules/branches/{quoted}")
    rules = [] if rules is _NOT_FOUND else rules
    if not isinstance(rules, list):
        raise RuntimeError("the branch rules answer was not a list")
    if any(isinstance(rule, dict) and rule.get("type") == "pull_request" for rule in rules):
        return REVIEW, f"a ruleset on {branch} requires a pull request"
    described = get(f"repos/{repository}/branches/{quoted}")
    if described is _NOT_FOUND:
        return DIRECT, f"{branch} does not exist on the host yet"
    if isinstance(described, dict) and described.get("protected") and not rules:
        return REVIEW, f"{branch} has classic branch protection"
    return DIRECT, f"{branch} allows a direct push"


def gitlab_route(get, repository: str, branch: str) -> tuple[str, str]:
    """Route for a GitLab branch, given a ``get(path)`` reader."""
    project = urllib.parse.quote(repository, safe="")
    quoted = urllib.parse.quote(branch, safe="")
    protected = get(f"projects/{project}/protected_branches/{quoted}")
    if protected is _NOT_FOUND:
        return DIRECT, f"{branch} is not a protected branch"
    levels = protected.get("push_access_levels") if isinstance(protected, dict) else None
    if not isinstance(levels, list):
        raise RuntimeError("the protected branch answer carried no push_access_levels")
    if all(isinstance(level, dict) and level.get("access_level") == 0 for level in levels):
        return REVIEW, f"{branch} is protected and nobody may push to it"
    return DIRECT, f"{branch} is protected but allows pushes"


def read(repo_root: str, target: str) -> dict[str, str]:
    """The route ``origin``'s policy names for ``target``, with its reason."""
    from yoke_cli.config import credentialed_git as cg
    from yoke_cli.config.credentialed_git_command import remote_url

    url = remote_url(repo_root, "origin", push=True)
    if not url:
        return _answer(DIRECT, "this checkout has no remote")
    web_url = cg.configured_web_url()
    is_github = cg.is_configured_github(url, web_url)
    try:
        selected = sign_in.select(
            url,
            is_github=is_github,
            app_token=(lambda: cg.stored_app_token(url, web_url)) if is_github else None,
            api_url=sign_in.configured_api_url(),
        )
    except (sign_in.SignInUnreadable, cg.CredentialedGitError) as exc:
        return _answer(UNREADABLE, f"no sign-in could read the branch policy: {exc}")
    repository = sign_in.repository_path(url)
    if selected.kind == sign_in.SIGN_IN_YOKE_APP:
        api_url = sign_in.configured_api_url()
        get, route_of = (lambda path: _app_get(api_url, path, selected.token)), github_route
    elif selected.kind in (sign_in.SIGN_IN_GH, sign_in.SIGN_IN_GLAB):
        tool = selected.kind
        get = lambda path: _cli_get(tool, selected.host, path)  # noqa: E731
        route_of = github_route if tool == sign_in.SIGN_IN_GH else gitlab_route
    else:
        reason = selected.note or "no Yoke App, gh or glab sign-in reaches it"
        return _answer(UNREADABLE, f"the branch policy is unreadable ({reason})", selected.kind)
    try:
        route, reason = route_of(get, repository, target)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        return _answer(UNREADABLE, f"reading the branch policy failed: {exc}", selected.kind)
    return _answer(route, reason, selected.kind)


__all__ = ["DIRECT", "REVIEW", "UNREADABLE", "github_route", "gitlab_route", "read"]
