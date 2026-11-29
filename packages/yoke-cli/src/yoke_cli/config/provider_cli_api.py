"""Call a site's API through the developer's own ``gh`` or ``glab`` sign-in.

Both CLIs carry the person's existing sign-in for one host and print the
whole HTTP answer with ``--include``, so every answer the host gave —
4xx included — comes back as ``(status, body)``. Only no answer at all (the
tool missing, signed out, unreachable, untrusted TLS) raises, as a named
:class:`~yoke_contracts.review_request.ReviewHostError` that says how to
recover. Requests never prompt, and token-shaped text is redacted before a
diagnostic leaves this module. Yoke stores no site token.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable, Mapping, Optional

from yoke_cli.config.gitlab_redaction import redact
from yoke_contracts import terminal_detached_process
from yoke_contracts.review_request import ReviewHostError

API_TIMEOUT_SECONDS = 30
_STATUS_LINE = re.compile(r"^HTTP/[0-9.]+\s+(\d{3})\b")
# Variables that would let a host other than the selected one answer.
_HOST_OVERRIDES = {
    "gh": ("GH_HOST",),
    "glab": ("GITLAB_HOST", "GL_HOST", "GITLAB_URI"),
}
_QUIET = {
    "gh": {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
    "glab": {"NO_PROMPT": "1", "GLAB_CHECK_UPDATE": "false", "GLAB_SEND_TELEMETRY": "false"},
}

Runner = Callable[..., subprocess.CompletedProcess]


def tool_environment(tool: str, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The caller's environment, prompt-free, with ``--hostname`` in charge."""
    env = dict(os.environ if environ is None else environ)
    for key in _HOST_OVERRIDES.get(tool, ()):
        env.pop(key, None)
    env.update(_QUIET.get(tool, {}))
    return env


def split_answer(stdout: str) -> tuple[Optional[int], Any]:
    """``(status, body)`` from ``--include`` output; ``(None, None)`` if absent."""
    text = (stdout or "").replace("\r\n", "\n")
    match = _STATUS_LINE.match(text)
    if not match:
        return None, None
    _headers, _, raw = text.partition("\n\n")
    raw = raw.strip()
    try:
        body: Any = json.loads(raw) if raw else None
    except ValueError:
        body = raw
    return int(match.group(1)), body


def _no_answer(tool: str, host: str, diagnostic: str) -> ReviewHostError:
    lowered = diagnostic.casefold()
    said = f" {tool} said: {diagnostic}" if diagnostic else ""
    if any(word in lowered for word in ("x509", "certificate", "tls:")):
        fix = (
            f"glab config set ca_cert <CA file> --host {host}"
            if tool == "glab"
            else "install the host's CA in the system trust store"
        )
        return ReviewHostError(
            "review_host_tls_untrusted",
            f"`{tool}` does not trust {host}'s TLS certificate; {fix}, then retry.{said}",
        )
    if any(
        word in lowered
        for word in ("auth login", "not logged", "not authenticated", "401",
                     "bad credentials", "unauthorized", "no token", "token is missing",
                     "expired")
    ):
        return ReviewHostError(
            "review_sign_in_expired",
            f"`{tool}` has no working sign-in for {host}. Run `{tool} auth login "
            f"--hostname {host}`, confirm with `{tool} auth status --hostname {host}`, "
            f"then rerun the merge.{said}",
        )
    return ReviewHostError(
        "review_host_unreachable",
        f"`{tool} api` got no answer from {host}. Check `{tool} auth status "
        f"--hostname {host}` and the network, then rerun the merge.{said}",
    )


def call(
    tool: str,
    host: str,
    method: str,
    path: str,
    body: Optional[dict] = None,
    *,
    runner: Runner = terminal_detached_process.run,
    environ: Mapping[str, str] | None = None,
) -> tuple[int, Any]:
    """One API request; ``path`` is relative (``repos/...``, ``graphql``)."""
    argv = [tool, "api", "--hostname", host, "--include", "-X", method, path]
    # Only a request with a body reads stdin; one without keeps the runner's
    # detached default rather than inheriting the caller's.
    sent: dict[str, Any] = {}
    if body is not None:
        argv += ["--input", "-", "-H", "Content-Type: application/json"]
        sent["input"] = json.dumps(body)
    try:
        result = runner(
            argv,
            **sent,
            capture_output=True,
            text=True,
            timeout=API_TIMEOUT_SECONDS,
            env=tool_environment(tool, environ),
        )
    except FileNotFoundError as exc:
        raise ReviewHostError(
            "review_tool_missing",
            f"`{tool}` is not installed or not on PATH. Install it, sign in with "
            f"`{tool} auth login --hostname {host}`, then rerun the merge.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ReviewHostError(
            "review_host_timeout",
            f"`{tool} api` did not answer from {host} within {API_TIMEOUT_SECONDS} "
            f"seconds. Check `{tool} auth status --hostname {host}`, then rerun the merge.",
        ) from exc
    status, answer = split_answer(result.stdout)
    if status is None:
        raise _no_answer(tool, host, redact((result.stderr or result.stdout or "").strip()))
    if status == 401:
        raise _no_answer(tool, host, redact(str(answer)))
    return status, answer


class CliGitHubApi:
    """:class:`~yoke_contracts.github_review_host.GitHubApi` over ``gh api``."""

    def __init__(self, host: str, *, runner: Runner = terminal_detached_process.run) -> None:
        self.host = host
        self.runner = runner

    def rest(self, method: str, path: str, body: Optional[dict] = None) -> tuple[int, Any]:
        return call("gh", self.host, method, path, body, runner=self.runner)

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        status, answer = call(
            "gh", self.host, "POST", "graphql",
            {"query": query, "variables": variables}, runner=self.runner,
        )
        errors = answer.get("errors") if isinstance(answer, dict) else None
        if status != 200 or errors or not isinstance(answer, dict):
            raise ReviewHostError(
                "review_request_unreadable",
                f"GitHub answered `gh api graphql` with HTTP {status}: "
                f"{redact(str(errors or answer))}. Check the repository is readable "
                f"with `gh repo view`, then rerun the merge.",
            )
        return answer.get("data") or {}


__all__ = ["API_TIMEOUT_SECONDS", "CliGitHubApi", "call", "split_answer", "tool_environment"]
