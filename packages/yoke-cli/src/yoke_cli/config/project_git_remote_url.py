"""Credential-free source URL policy for project Git operations."""

from __future__ import annotations

import re
import urllib.parse

from yoke_contracts import github_origin
from yoke_cli.config.project_onboard_support import ProjectOnboardError


def clean_remote_url(url: str, *, web_url: str | None = None) -> str:
    """Return a credential-free HTTPS URL for a GitHub or public Git remote."""

    raw = str(url or "").strip()
    endpoint = github_origin.validate_github_web_endpoint(web_url)
    try:
        repository = github_origin.normalize_github_repository(
            raw, web_url=endpoint.base_url,
        )
    except github_origin.GitHubApiOriginError:
        return _clean_public_https_remote(raw, configured_origin=endpoint.origin)
    return endpoint.url(f"/{repository}.git")


def existing_checkout_origin(url: str, *, web_url: str | None = None) -> str:
    """Accept an existing checkout's origin, keeping SSH and local paths as is.

    Setup never clones from this origin, so the clone-only HTTPS rule does not
    apply. Credentials and transport helpers stay refused.
    """

    raw = str(url or "").strip()
    try:
        return clean_remote_url(raw, web_url=web_url)
    except ProjectOnboardError:
        if not _is_ssh_or_local_path(raw):
            raise
    return raw


def is_configured_github_remote(
    url: str, *, web_url: str | None = None,
) -> bool:
    """Whether ``url`` names a repo on the exact configured GitHub origin."""

    endpoint = github_origin.validate_github_web_endpoint(web_url)
    try:
        github_origin.normalize_github_repository(
            url, web_url=endpoint.base_url,
        )
    except github_origin.GitHubApiOriginError:
        return False
    return True


def _is_ssh_or_local_path(raw: str) -> bool:
    if not raw or any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        return False
    # An "@" after a ":" can hide a password, even when encoded. Skip the ":" in
    # ssh:// or a drive prefix.
    rest = re.sub(r"^(?:ssh://|[a-z]:(?=[/\\]))", "", raw, flags=re.IGNORECASE)
    while (decoded := urllib.parse.unquote(rest)) != rest:
        rest = decoded
    if "@" in rest.partition(":")[2]:
        return False
    if "://" in raw:
        try:
            parsed = urllib.parse.urlsplit(raw)
            parsed.port  # an invalid port raises
        except ValueError:
            return False
        return (
            parsed.scheme.casefold() == "ssh"
            and bool(parsed.hostname and parsed.path.strip("/"))
            and not (parsed.query or parsed.fragment)
            and "@" not in rest.partition("/")[2]  # can hide a login
        )
    if re.match(r"(?:[A-Za-z]:|\.\.?|~)?[/\\]", raw) or ":" not in raw:
        return True  # a POSIX, relative, Windows drive or UNC path
    # SCP-style SSH. A second ":" is a transport helper.
    return re.fullmatch(r"(?:[^@:/\\\s]+@)?[^@:/\\\s]+:[^:].*", raw) is not None


def _clean_public_https_remote(raw: str, *, configured_origin: str) -> str:
    """Validate a non-GitHub source without enabling credential fallback."""

    error = (
        "repository must be a credential-free HTTPS clone URL or a configured "
        "GitHub repository reference"
    )
    if not raw or "\\" in raw or any(
        char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F
        for char in raw
    ):
        raise ProjectOnboardError(error)
    try:
        parsed = urllib.parse.urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise ProjectOnboardError(error) from exc
    decoded_path = urllib.parse.unquote(parsed.path)
    configured_host = str(
        urllib.parse.urlsplit(configured_origin).hostname or ""
    ).casefold()
    host = str(parsed.hostname or "").casefold()
    if (
        parsed.scheme.casefold() != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.strip("/")
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in decoded_path)
        or "\\" in decoded_path
        or any(part in {".", ".."} for part in decoded_path.split("/"))
        or (host == "github.com" and configured_host != "github.com")
    ):
        raise ProjectOnboardError(error)
    try:
        normalized_host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ProjectOnboardError("repository hostname is invalid") from exc
    authority = (
        f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    )
    if port is not None:
        authority = f"{authority}:{port}"
    return urllib.parse.urlunsplit(("https", authority, parsed.path, "", ""))


__all__ = [
    "clean_remote_url",
    "existing_checkout_origin",
    "is_configured_github_remote",
]
