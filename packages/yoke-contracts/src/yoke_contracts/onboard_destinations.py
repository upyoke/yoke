"""Deployment-destination vocabulary for ``yoke setup``.

One shared Yoke engine, three deployment destinations: the machine's own
embedded local universe, a self-hosted team server, or the hosted platform
at upyoke.com. The destination an onboarding run picks changes only the
sign-in step — local replaces sign-in with the local-universe bootstrap,
server connects to a pasted URL, hosted connects to the platform endpoints
— and is stored as a non-secret input so resumed runs restore it.

Dependency-light on purpose: the non-interactive CLI lane resolves the
destination without importing any Textual-backed wizard module.
"""

from __future__ import annotations

import re
import urllib.parse

from yoke_contracts.api_urls import (
    HOSTED_PLATFORM_URL,
    HOSTED_PROD_API_URL,
    HOSTED_PUBLIC_SITE_URLS,
    HOSTED_STAGE_API_URL,
    HOSTED_STAGE_PLATFORM_URL,
)
from yoke_contracts.deployment_destination import (  # noqa: F401
    DESTINATIONS,
    DESTINATION_HOSTED,
    DESTINATION_LOCAL,
    DESTINATION_SERVER,
)

#: The public-launch picker starts with the private, no-signup path. Hosted
#: and team-server destinations remain one explicit selection away.
DEFAULT_DESTINATION = DESTINATION_LOCAL

#: Environment override giving non-interactive parity with the picker:
#: ``local`` / ``hosted`` name destinations directly; an http(s) URL means
#: a team server at that URL.
DESTINATION_OVERRIDE = "YOKE_ONBOARD_DESTINATION"

#: Hosted-platform environment ids — the row values of the hosted lane's
#: environment select. A hosted sign-in saves its connection under the org
#: name unless ``--env`` names it something other than these selectors.
ENV_PRODUCTION = "prod"
ENV_STAGE = "stage"

#: Machine-config env label the sign-in destinations default to when no
#: explicit ``--env`` was given (the hosted production id; a team server
#: keeps the same default label unless overridden).
DEFAULT_SIGN_IN_ENV = ENV_PRODUCTION

_HOSTED_URLS = frozenset(
    url.rstrip("/") for url in (HOSTED_PROD_API_URL, HOSTED_STAGE_API_URL)
)
_HOSTED_PLATFORM_URLS = tuple(
    urllib.parse.urlsplit(url)
    for url in (HOSTED_PLATFORM_URL, HOSTED_STAGE_PLATFORM_URL)
)
_HOSTED_ENVIRONMENTS = (
    (ENV_PRODUCTION, urllib.parse.urlsplit(HOSTED_PLATFORM_URL)),
    (ENV_STAGE, urllib.parse.urlsplit(HOSTED_STAGE_PLATFORM_URL)),
)


# Hosted addresses a person may type, each mapped to the hosted app it means.
# The public website serves no Yoke API, so it means the production app.
_HOSTED_ADDRESSES = {
    HOSTED_PLATFORM_URL: HOSTED_PLATFORM_URL,
    HOSTED_STAGE_PLATFORM_URL: HOSTED_STAGE_PLATFORM_URL,
    **{site: HOSTED_PLATFORM_URL for site in HOSTED_PUBLIC_SITE_URLS},
}


def hosted_platform_url(url: object) -> str | None:
    """The hosted app a typed address names, or None for any other address."""
    return _HOSTED_ADDRESSES.get(str(url or "").strip().rstrip("/").lower())


def is_hosted_url(api_url: object) -> bool:
    """Whether ``api_url`` is one of the hosted-platform endpoints."""
    value = hosted_platform_url(api_url) or str(api_url or "").strip().rstrip("/")
    if value in _HOSTED_URLS:
        return True
    parsed = urllib.parse.urlsplit(value)
    return any(
        parsed.scheme == platform.scheme
        and parsed.netloc == platform.netloc
        and not parsed.query
        and not parsed.fragment
        and (not parsed.path or bool(re.fullmatch(r"/api/orgs/[^/]+", parsed.path)))
        for platform in _HOSTED_PLATFORM_URLS
    )


def hosted_environment_for_url(api_url: object) -> str | None:
    """Return the hosted environment selected by one hosted URL."""
    if not is_hosted_url(api_url):
        return None
    value = hosted_platform_url(api_url) or str(api_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(value)
    for env_name, platform in _HOSTED_ENVIRONMENTS:
        if parsed.scheme == platform.scheme and parsed.netloc == platform.netloc:
            return env_name
    return None


def matches_stored_hosted_authority(
    selected_api_url: object,
    stored_api_url: object,
) -> bool:
    """Whether a hosted selector may reuse one stored tenant authority.

    ``--connect https://app.upyoke.com`` selects the hosted deployment, while
    the durable machine connection is tenant-scoped under
    ``/api/orgs/<slug>`` on that same origin.  Treat that pair as the same
    authority without allowing the selector to cross origins or to collapse
    the distinct legacy production/stage API hosts.
    """

    selected = str(selected_api_url or "").strip().rstrip("/")
    stored = str(stored_api_url or "").strip().rstrip("/")
    if selected == stored:
        return bool(selected)
    if not (is_hosted_url(selected) and is_hosted_url(stored)):
        return False
    selected_parts = urllib.parse.urlsplit(selected)
    stored_parts = urllib.parse.urlsplit(stored)
    return (
        selected_parts.scheme == stored_parts.scheme
        and selected_parts.netloc == stored_parts.netloc
        and not selected_parts.path
        and bool(re.fullmatch(r"/api/orgs/[^/]+", stored_parts.path))
    )


def destination_for_api_url(api_url: object) -> str:
    """The destination an explicit API URL implies."""
    return DESTINATION_HOSTED if is_hosted_url(api_url) else DESTINATION_SERVER


def resolve_choice(
    *,
    local_flag: bool = False,
    connect_url: str | None = None,
    override_value: str | None = None,
    resumed: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve ``(destination, api_url)`` from the non-interactive inputs.

    Precedence: explicit flags (``--local`` / ``--connect URL``), then the
    :data:`DESTINATION_OVERRIDE` environment value, then a resumed run's
    stored destination. Returns ``(None, None)`` when nothing chose one —
    the interactive wizard then shows the picker, and the flag-driven lane
    keeps today's ``--env``/``--api-url`` semantics. Raises ``ValueError``
    for an unusable override value.
    """
    if local_flag:
        return DESTINATION_LOCAL, None
    url = str(connect_url or "").strip()
    if url:
        url = hosted_platform_url(url) or url
        return destination_for_api_url(url), url
    overridden = _parse_override(override_value)
    if overridden is not None:
        return overridden
    stored = str(resumed or "").strip()
    if stored in DESTINATIONS:
        return stored, None
    return None, None


def _parse_override(value: str | None) -> tuple[str, str | None] | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text in (DESTINATION_LOCAL, DESTINATION_HOSTED):
        return text, None
    if text.startswith(("http://", "https://")):
        text = hosted_platform_url(text) or text
        return destination_for_api_url(text), text
    if text == DESTINATION_SERVER:
        raise ValueError(
            f"{DESTINATION_OVERRIDE}={text!r} does not name a server; set it "
            "to the server URL instead (e.g. https://api.mycompany.com)"
        )
    raise ValueError(
        f"{DESTINATION_OVERRIDE} must be 'local', 'hosted', or a server URL; "
        f"got {text!r}"
    )


__all__ = [
    "DEFAULT_DESTINATION",
    "DEFAULT_SIGN_IN_ENV",
    "DESTINATIONS",
    "DESTINATION_HOSTED",
    "DESTINATION_LOCAL",
    "DESTINATION_OVERRIDE",
    "DESTINATION_SERVER",
    "ENV_PRODUCTION",
    "ENV_STAGE",
    "destination_for_api_url",
    "hosted_environment_for_url",
    "hosted_platform_url",
    "is_hosted_url",
    "matches_stored_hosted_authority",
    "resolve_choice",
]
