"""Select the GitLab host and full project path from a checkout's remote."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass

from yoke_cli.config import credentialed_git_command
from yoke_cli.config.gitlab_redaction import redact

_SCP_REMOTE_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")


class GitLabMergeRequestError(RuntimeError):
    """A named refusal: ``reason`` is stable; the message names the recovery."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class GitLabRepository:
    """The selected GitLab host and full project path (nested groups kept)."""

    host: str
    path: str

    @property
    def api_project(self) -> str:
        return urllib.parse.quote(self.path, safe="")


def gitlab_repository(remote_url: str) -> GitLabRepository:
    """Parse an HTTPS, ``ssh://`` or scp-style GitLab remote URL."""

    raw = str(remote_url or "").strip()
    if not raw or any(char.isspace() for char in raw):
        raise _unrecognised(raw)
    if "://" in raw:
        parsed = urllib.parse.urlsplit(raw)
        scheme = parsed.scheme.casefold()
        try:
            port = parsed.port
        except ValueError as exc:
            raise _unrecognised(raw) from exc
        if scheme not in {"https", "ssh"} or parsed.query or parsed.fragment:
            raise _unrecognised(raw)
        host = str(parsed.hostname or "").casefold()
        # An SSH port is not the web API port, so only HTTPS keeps it.
        if scheme == "https" and port is not None:
            host = f"{host}:{port}"
        path = urllib.parse.unquote(parsed.path)
    else:
        match = _SCP_REMOTE_RE.match(raw)
        if not match:
            raise _unrecognised(raw)
        host, path = match.group(1).casefold(), match.group(2)
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    parts = path.split("/")
    if (
        not host
        or len(parts) < 2
        or any(part in {"", ".", ".."} or part.startswith("-") for part in parts)
        or any(ord(char) < 0x20 or char in "\\?#" for char in path)
    ):
        raise _unrecognised(raw)
    return GitLabRepository(host=host, path="/".join(parts))


def selected_repository(checkout: str, *, remote: str = "origin") -> GitLabRepository:
    """Select the GitLab repository from ``checkout``'s ``remote``."""

    fetch_url = credentialed_git_command.remote_url(checkout, remote)
    if not fetch_url:
        raise GitLabMergeRequestError(
            "repository_not_selected",
            f"The checkout at {checkout} has no `{remote}` remote, so no GitLab "
            "repository is selected. Add it with `git remote add "
            f"{remote} <GitLab project URL>` and retry.",
        )
    repository = gitlab_repository(fetch_url)
    push_url = credentialed_git_command.remote_url(checkout, remote, push=True)
    if push_url and push_url != fetch_url:
        pushed = gitlab_repository(push_url)
        if pushed != repository:
            raise GitLabMergeRequestError(
                "repository_ambiguous",
                f"`{remote}` fetches from {repository.host}/{repository.path} "
                f"but pushes to {pushed.host}/{pushed.path}, so the merge "
                "request's repository is ambiguous. Point both at one project "
                f"with `git remote set-url --push {remote} <fetch URL>` and retry.",
            )
    return repository


def _unrecognised(raw: str) -> GitLabMergeRequestError:
    return GitLabMergeRequestError(
        "repository_unrecognised",
        f"The remote URL {redact(raw)!r} does not name a GitLab project as "
        "host/group/project. Set it to the project's HTTPS or SSH URL with "
        "`git remote set-url origin <URL>` and retry.",
    )


__all__ = [
    "GitLabMergeRequestError",
    "GitLabRepository",
    "gitlab_repository",
    "selected_repository",
]
