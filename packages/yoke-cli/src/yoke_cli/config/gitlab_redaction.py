"""Redact GitLab tokens, auth headers and URL credentials from diagnostics."""

from __future__ import annotations

import re

from yoke_cli.config.project_git_diagnostics import (
    REDACTED_GIT_SECRET,
    scrub_git_diagnostic,
)

_GITLAB_TOKEN_RE = re.compile(
    r"\bgl(?:pat|oas|dt|rt|cbt|ptt|ft|imt|agent|soat|ffct|wt)-[A-Za-z0-9_.-]{8,}"
)
_TOKEN_HEADER_RE = re.compile(
    r"\b(private-token|job-token|authorization)(\s*[:=]\s*)(?:bearer\s+)?\S+",
    re.IGNORECASE,
)
_URL_USERINFO_RE = re.compile(r"(https?://)[^/\s@]+@")


def redact(value: object) -> str:
    """Remove GitLab tokens, auth headers and URL credentials, then cap."""

    text = _GITLAB_TOKEN_RE.sub(REDACTED_GIT_SECRET, str(value or ""))
    text = _TOKEN_HEADER_RE.sub(rf"\1\2{REDACTED_GIT_SECRET}", text)
    text = _URL_USERINFO_RE.sub(rf"\1{REDACTED_GIT_SECRET}@", text)
    return scrub_git_diagnostic(text).strip()


__all__ = ["redact"]
