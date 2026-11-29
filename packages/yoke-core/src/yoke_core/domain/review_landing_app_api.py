"""The GitHub API as the Yoke GitHub App reaches one project's repository.

The App host for review is :class:`~yoke_contracts.github_review_host.
GitHubReviewHost` over this transport. Reads use the installation; opening
and merging a pull request use the developer's App user authorization,
because a pull request belongs to whoever opened it and a ruleset may count
the App differently from the person for the approvals it requires.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from yoke_contracts.github_app_installation_permissions import (
    GITHUB_CONTENTS_READ_PERMISSION_LEVELS as CONTENTS_READ,
    GITHUB_CONTENTS_WRITE_PERMISSION_LEVELS as CONTENTS_WRITE,
    GITHUB_PULL_REQUESTS_READ_PERMISSION_LEVELS as PR_READ,
    GITHUB_PULL_REQUESTS_WRITE_PERMISSION_LEVELS as PR_WRITE,
)
from yoke_contracts.github_review_host import GitHubReviewHost
from yoke_contracts.review_request import PROVIDER_APP, ReviewHostError

from yoke_core.domain.gh_rest_transport import (
    RestRequest,
    RestTransportError,
    request_with_retry,
)
from yoke_core.domain.merge_context import MergeContext
from yoke_core.domain.merge_github_queue import graphql_with_auth, resolve_auth_detail
from yoke_core.domain.project_github_auth import GITHUB_AUTHORITY_USER

_READ = {**PR_READ, **CONTENTS_READ}
_WRITE = {**PR_WRITE, **CONTENTS_WRITE}


class AppGitHubApi:
    """:class:`~yoke_contracts.github_review_host.GitHubApi` over the App."""

    def __init__(self, ctx: MergeContext) -> None:
        self.ctx = ctx

    def _auth(self, write: bool):
        auth, error = resolve_auth_detail(
            self.ctx,
            _WRITE if write else _READ,
            **({"required_authority": GITHUB_AUTHORITY_USER} if write else {}),
        )
        if error or auth is None:
            raise ReviewHostError(
                "review_sign_in_expired",
                f"the Yoke GitHub App cannot act on project {self.ctx.project}: "
                f"{error}. Run `yoke github status`, then `yoke github connect` if "
                "the authorization expired, and rerun the merge.",
            )
        return auth

    def rest(self, method: str, path: str, body: Optional[dict] = None) -> tuple[int, Any]:
        auth = self._auth(write=method != "GET")
        try:
            response = request_with_retry(
                RestRequest(method=method, path=f"/{path.lstrip('/')}", body=body),
                token=auth.token,
            )
        except RestTransportError as exc:
            status = getattr(exc, "status", None)
            if not status or status == 401:
                raise ReviewHostError(
                    "review_host_unreachable",
                    f"GitHub gave no usable answer to {method} {path}: {exc}. "
                    "Run `yoke github status`, then rerun the merge.",
                ) from exc
            try:
                answer = json.loads(exc.body or "")
            except ValueError:
                answer = {"message": exc.body or str(exc)}
            return int(status), answer
        return int(response.status), response.body

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        data, error = graphql_with_auth(
            self._auth(write=False), query=query, variables=variables,
            required_permissions=_READ,
        )
        if error:
            raise ReviewHostError(
                "review_request_unreadable",
                f"GitHub could not be read through the Yoke GitHub App: {error}. "
                "Run `yoke github status`, then rerun the merge.",
            )
        return data or {}


def app_review_host(ctx: MergeContext) -> GitHubReviewHost:
    """The App's review host for the repository the project is bound to."""
    api = AppGitHubApi(ctx)
    return GitHubReviewHost(api, api._auth(write=False).repo, provider=PROVIDER_APP)


__all__ = ["AppGitHubApi", "app_review_host"]
