"""Read one GitLab merge request through the developer's own ``glab`` sign-in.

Yoke stores no GitLab credential. The checkout's remote selects the host and
the full (possibly nested) project path; ``glab api --hostname HOST`` then
answers with whatever sign-in ``glab`` already holds for that host, including
a self-managed host's ``ca_cert`` from ``glab``'s own config. The read never
prompts, never writes to GitLab and redacts any token-shaped text before a
diagnostic leaves this module.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from yoke_cli.config.gitlab_repository_selection import (
    GitLabMergeRequestError,
    GitLabRepository,
)
from yoke_cli.config.gitlab_redaction import redact
from yoke_contracts import terminal_detached_process

GLAB_TIMEOUT_SECONDS = 30
# Variables that would let something other than the selected host answer.
_HOST_OVERRIDE_ENV = ("GITLAB_HOST", "GL_HOST", "GITLAB_URI")
_COMMIT_SHA_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class GitLabPipeline:
    id: int
    status: str
    sha: str
    web_url: str


@dataclass(frozen=True)
class GitLabMergeRequest:
    iid: int
    web_url: str
    state: str
    source_branch: str
    source_sha: str
    target_branch: str
    pipeline: GitLabPipeline | None


def read_merge_request(
    repository: GitLabRepository,
    *,
    source_branch: str,
    target_branch: str,
    runner: Runner = terminal_detached_process.run,
    environ: Mapping[str, str] | None = None,
) -> GitLabMergeRequest:
    """Return the one open merge request from ``source_branch`` to ``target_branch``."""

    for label, branch in (("source", source_branch), ("target", target_branch)):
        if not branch or branch.startswith("-") or any(
            char.isspace() or ord(char) < 0x20 for char in branch
        ):
            raise GitLabMergeRequestError(
                "branch_invalid",
                f"The {label} branch {branch!r} is not a usable branch name; "
                "pass the lane branch and the target branch it merges into.",
            )
    query = urllib.parse.urlencode(
        {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "state": "opened",
            "per_page": "2",
        }
    )
    base = f"projects/{repository.api_project}/merge_requests"
    listed = _glab_api(repository, f"{base}?{query}", runner, environ)
    if not isinstance(listed, list):
        raise _invalid_response(repository)
    where = (
        f"{repository.host}/{repository.path} from `{source_branch}` "
        f"into `{target_branch}`"
    )
    if not listed:
        raise GitLabMergeRequestError(
            "merge_request_not_found",
            f"No open merge request on {where}. Open one with `glab mr create "
            f"--source-branch {source_branch} --target-branch {target_branch}` "
            "or check the branch names.",
        )
    if len(listed) > 1:
        raise GitLabMergeRequestError(
            "merge_request_ambiguous",
            f"More than one open merge request on {where}; close the extra "
            f"ones (`glab mr list --source-branch {source_branch} -R "
            f"{repository.host}/{repository.path}`) and retry.",
        )
    iid = listed[0].get("iid") if isinstance(listed[0], dict) else None
    if not isinstance(iid, int) or isinstance(iid, bool) or iid < 1:
        raise _invalid_response(repository)
    detail = _glab_api(repository, f"{base}/{iid}", runner, environ)
    request = _merge_request(detail, repository)
    if (request.iid, request.source_branch, request.target_branch) != (
        iid, source_branch, target_branch,
    ):
        raise _invalid_response(repository)
    return request


def _glab_api(
    repository: GitLabRepository,
    endpoint: str,
    runner: Runner,
    environ: Mapping[str, str] | None,
) -> Any:
    argv = ["glab", "api", "--hostname", repository.host, endpoint]
    try:
        result = runner(
            argv,
            capture_output=True,
            text=True,
            timeout=GLAB_TIMEOUT_SECONDS,
            env=glab_environment(environ),
        )
    except FileNotFoundError as exc:
        raise GitLabMergeRequestError(
            "glab_missing",
            "`glab` is not installed or not on PATH. Install the GitLab CLI "
            "(https://gitlab.com/gitlab-org/cli), sign in with `glab auth "
            f"login --hostname {repository.host}`, and retry.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise GitLabMergeRequestError(
            "glab_timeout",
            f"`glab api` did not answer from {repository.host} within "
            f"{GLAB_TIMEOUT_SECONDS} seconds. Check the host is reachable with "
            f"`glab auth status --hostname {repository.host}` and retry.",
        ) from exc
    if result.returncode != 0:
        raise _classified_failure(repository, redact(result.stderr or result.stdout))
    try:
        return json.loads(result.stdout or "")
    except ValueError as exc:
        raise _invalid_response(repository) from exc


def glab_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The caller's environment, prompt-free, with the selected host in charge.

    ``glab``'s config directory, ``HOME`` and CA variables pass through
    unchanged: they carry the developer's sign-in and self-managed trust.
    """

    env = dict(os.environ if environ is None else environ)
    for key in _HOST_OVERRIDE_ENV:
        env.pop(key, None)
    env["NO_PROMPT"] = "1"
    env["GLAB_CHECK_UPDATE"] = "false"
    env["GLAB_SEND_TELEMETRY"] = "false"
    return env


def _classified_failure(
    repository: GitLabRepository, diagnostic: str
) -> GitLabMergeRequestError:
    host, lowered = repository.host, diagnostic.casefold()
    said = f" glab said: {diagnostic}" if diagnostic else ""
    if any(word in lowered for word in ("x509", "certificate", "tls:")):
        return GitLabMergeRequestError(
            "gitlab_tls_untrusted",
            f"`glab` does not trust {host}'s TLS certificate. Point glab at the "
            f"host's CA with `glab config set ca_cert <CA file> --host {host}` "
            f"and retry.{said}",
        )
    if any(
        word in lowered
        for word in ("401", "unauthorized", "glab auth login", "not authenticated",
                     "no token", "token is missing")
    ):
        return GitLabMergeRequestError(
            "glab_not_signed_in",
            f"`glab` has no working sign-in for {host}. Run `glab auth login "
            f"--hostname {host}`, confirm with `glab auth status --hostname "
            f"{host}`, and retry.{said}",
        )
    if "404" in lowered or "403" in lowered or "not found" in lowered:
        return GitLabMergeRequestError(
            "gitlab_project_unreadable",
            f"{host} has no project {repository.path} readable by glab's "
            "signed-in account. Check the remote URL and that the account can "
            f"open the project, then retry.{said}",
        )
    return GitLabMergeRequestError(
        "glab_failed",
        f"`glab api` failed against {host}/{repository.path}. Run `glab auth "
        f"status --hostname {host}` and retry.{said}",
    )


def _merge_request(payload: Any, repository: GitLabRepository) -> GitLabMergeRequest:
    if not isinstance(payload, dict):
        raise _invalid_response(repository)
    iid, sha = payload.get("iid"), payload.get("sha")
    texts = [payload.get(key) for key in ("web_url", "state", "source_branch",
                                          "target_branch")]
    if (
        not isinstance(iid, int)
        or isinstance(iid, bool)
        or not isinstance(sha, str)
        or not _COMMIT_SHA_RE.fullmatch(sha)
        or not all(isinstance(text, str) and text for text in texts)
    ):
        raise _invalid_response(repository)
    web_url, state, source_branch, target_branch = texts
    return GitLabMergeRequest(
        iid=iid,
        web_url=web_url,
        state=state,
        source_branch=source_branch,
        source_sha=sha,
        target_branch=target_branch,
        pipeline=_pipeline(payload.get("head_pipeline"), repository),
    )


def _pipeline(payload: Any, repository: GitLabRepository) -> GitLabPipeline | None:
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise _invalid_response(repository)
    pid, status, sha = payload.get("id"), payload.get("status"), payload.get("sha")
    if (
        not isinstance(pid, int)
        or isinstance(pid, bool)
        or not isinstance(status, str)
        or not status
        or not isinstance(sha, str)
        or not _COMMIT_SHA_RE.fullmatch(sha)
    ):
        raise _invalid_response(repository)
    return GitLabPipeline(
        id=pid, status=status, sha=sha, web_url=str(payload.get("web_url") or "")
    )


def _invalid_response(repository: GitLabRepository) -> GitLabMergeRequestError:
    return GitLabMergeRequestError(
        "glab_response_invalid",
        f"`glab api` answered {repository.host}/{repository.path} with a "
        "response that is not a GitLab merge request. Update glab "
        "(`glab version`) and retry.",
    )


__all__ = [
    "GLAB_TIMEOUT_SECONDS",
    "GitLabMergeRequest",
    "GitLabMergeRequestError",
    "GitLabPipeline",
    "GitLabRepository",
    "glab_environment",
    "read_merge_request",
]
