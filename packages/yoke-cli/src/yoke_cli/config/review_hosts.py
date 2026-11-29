"""The developer's own review host for a checkout's ``origin``.

Review opens on the same sign-in the repository's clone, fetch and push
use (:mod:`yoke_cli.config.repository_sign_in`). The App host lives with
the project's App binding in the engine; this module supplies the two the
developer brings: ``gh`` for GitHub and ``glab`` for GitLab.
"""

from __future__ import annotations

from yoke_cli.config import repository_sign_in as sign_in
from yoke_contracts.github_review_host import GitHubReviewHost
from yoke_contracts.review_request import ReviewHost, ReviewHostError


def _origin(repo_root: str) -> str:
    from yoke_cli.config.credentialed_git_command import remote_url

    return remote_url(repo_root, "origin", push=True) or ""


def review_sign_in(repo_root: str) -> dict[str, str]:
    """``{"kind": ..., "note": ...}``: the sign-in ``origin`` selects."""
    from yoke_cli.config import credentialed_git as cg

    url = _origin(repo_root)
    if not url:
        return {"kind": "", "note": "this checkout has no remote"}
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
        return {"kind": "", "note": str(exc)}
    return {"kind": selected.kind, "note": selected.note}


def review_host(repo_root: str, kind: str) -> ReviewHost:
    """The ``gh`` or ``glab`` host for ``origin``; refuses any other kind."""
    from yoke_cli.config.gitlab_repository_selection import (
        GitLabMergeRequestError,
        selected_repository,
    )
    from yoke_cli.config.gitlab_review_host import GitLabReviewHost
    from yoke_cli.config.provider_cli_api import CliGitHubApi

    url = _origin(repo_root)
    if kind == sign_in.SIGN_IN_GH:
        return GitHubReviewHost(
            CliGitHubApi(sign_in.host_of(url)),
            sign_in.repository_path(url),
            provider=sign_in.SIGN_IN_GH,
        )
    if kind == sign_in.SIGN_IN_GLAB:
        try:
            return GitLabReviewHost(selected_repository(repo_root))
        except GitLabMergeRequestError as exc:
            raise ReviewHostError(exc.reason, str(exc)) from exc
    raise ReviewHostError(
        "review_host_unavailable",
        f"no gh or glab sign-in reaches {url or 'this checkout'}; install gh or glab "
        "and sign in, or merge it on the host yourself.",
    )


def review_access(repo_root: str) -> dict:
    """What can open reviews for ``origin`` (the facts ``yoke status`` prints)."""
    from pathlib import Path

    from yoke_cli.config.status_repository import repository_status

    return repository_status(Path(repo_root), check_reachability=True)


__all__ = ["review_access", "review_host", "review_sign_in"]
