"""Preload of stored machine-config references into the wizard result."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.config import onboard_wizard_stored_github
from yoke_contracts.onboard_destinations import (
    DEFAULT_SIGN_IN_ENV,
    matches_stored_hosted_authority as _matches_hosted,
)
from yoke_cli.config.onboard_wizard import WizardDefaults


class _Shell(Protocol):  # pragma: no cover - structural typing only
    result: Any
    _stored_yoke_token_available: bool
    _stored_machine_github_api_url: str | None


def _stored_connection(
    config_path: Any, env_name: str | None, *, explicit_alias: bool
) -> Any:
    """The saved connection this run may reuse, or ``None``.

    When a defaulted name is missing, approval may have activated a connection
    named for the org. Reuse it if its URL matches. An explicit ``--env`` name
    must resolve on its own.
    """
    try:
        return machine_config.active_connection(config_path, explicit_env=env_name)
    except (OSError, RuntimeError, ValueError):
        if explicit_alias or env_name != DEFAULT_SIGN_IN_ENV:
            return None
    try:
        return machine_config.active_connection(config_path)
    except (OSError, RuntimeError, ValueError):
        return None


class StoredConnectionHydration:
    def _hydrate_stored_credentials(self: _Shell, defaults: WizardDefaults) -> None:
        """Preload reusable token-file references from machine config.

        The wizard still verifies every secret before using it. This only saves
        the operator from re-entering file paths already recorded in the machine
        config. Saved project checkouts are not preloaded: they belong to one
        connection, so the Project step reads them for the connection chosen.
        """

        self._hydrate_stored_yoke_connection(defaults)
        self._hydrate_stored_github_connection()

    def _hydrate_stored_yoke_connection(self: _Shell, defaults: WizardDefaults) -> None:
        if defaults.token:
            return
        connection = _stored_connection(
            self.result.config_path,
            defaults.env_name,
            explicit_alias=bool(defaults.private_connect_alias),
        )
        if connection is None:
            return
        if str(connection.get("transport") or "") != "https":
            return
        api_url = str(connection.get("api_url") or "").strip()
        if not api_url:
            return
        if defaults.api_url and not _matches_hosted(defaults.api_url, api_url):
            return
        source = connection.get("credential_source")
        if not isinstance(source, dict) or source.get("kind") != "token_file":
            return
        token_file = str(source.get("path") or "").strip()
        if not token_file:
            return
        token_path = Path(token_file).expanduser()
        if not token_path.is_file():
            return
        # A preset token file is a manual source unless it is this stored
        # connection's own file, as when a resumed run reloads the saved
        # sign-in; that one still counts as the reusable approval.
        if defaults.token_file and Path(defaults.token_file).expanduser() != token_path:
            return
        self.result.env_name = str(connection.get("env") or self.result.env_name)
        self.result.api_url = api_url
        self.result.token_file = str(token_path)
        self.result.token_source_kind = "token_file"
        self._stored_yoke_token_available = True

    def _hydrate_stored_github_connection(self: _Shell) -> None:
        api_url = onboard_wizard_stored_github.stored_api_url(self.result.config_path)
        if api_url is None:
            return
        self.result.machine_github_saved = True
        self._stored_machine_github_api_url = api_url


__all__ = ["StoredConnectionHydration"]
