"""Fetch the repository during the Project step, before Review.

The clone runs here, as a visible Project step, so a fetch failure surfaces
while the operator can still pick another folder or retry, and Review lists
writes against a checkout that already exists.

Fetching is the only thing that runs early. Creating or re-homing a repository
still belongs to Apply: those change GitHub, while cloning only fills the new
folder the operator just named.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from yoke_cli.config import onboard_wizard_github_state as github_state
from yoke_cli.config import project_onboard_clone
from yoke_cli.config.onboard_wizard import github_connected
from yoke_cli.config.onboard_wizard_widgets import STEP_PROJECT
from yoke_cli.config.project_clone_support import ClonePlan
from yoke_cli.config.setup_prompt import TONE_ERROR, SelectionRow, SetupPrompt
from yoke_cli.config.setup_run_facts import CLONED_CHECKOUT, checkout_key

if TYPE_CHECKING:  # pragma: no cover - typing only
    from yoke_cli.config.onboard_wizard_state import _View

FETCH_ERROR_ROWS = [
    SelectionRow("retry", "Try again", "fetch the repository again"),
    SelectionRow("choose-folder", "Choose another folder", "pick a new location"),
]


class _Shell(Protocol):  # pragma: no cover - structural typing only
    result: Any
    _run_facts: Any

    def _goto(self, view: "_View") -> None: ...
    def _run_checking(self, **kwargs) -> None: ...
    def _goto_clone_folder(self) -> None: ...
    def _goto_clone_outcome(self) -> None: ...
    def _after_existing_project_ready(self) -> None: ...


class CheckoutFetchFlow:
    """Materialize the clone, then continue to the clone outcome."""

    def _fetch_checkout(self: _Shell) -> None:
        self._run_checking(
            step=STEP_PROJECT,
            title="Fetching the repository.",
            message="Cloning it into your folder before anything is installed.",
            work=self._materialize_checkout,
            on_success=lambda _reused: self._after_checkout_ready(),
            on_error=self._goto_checkout_fetch_error,
            group="onboard-checkout-fetch",
            blocks_quit=True,
        )

    def _materialize_checkout(self: _Shell) -> bool:
        """Clone into the chosen folder, reusing a clone already there."""
        root = Path(str(self.result.project_checkout)).expanduser()
        reused = project_onboard_clone.resumable_clone_with_machine_access(
            root,
            str(self.result.project_remote_url or ""),
            plan=ClonePlan(
                use_machine_github=github_connected(self.result),
                fork_web_url=github_state.clone_web_url(self.result),
            ),
            config_path=self.result.config_path,
            service_api_url=self.result.api_url or None,
            local_connection_selected=not self.result.api_url,
        )
        if not reused:
            self._run_facts.record(CLONED_CHECKOUT, checkout_key(root))
        return reused

    def _after_checkout_ready(self: _Shell) -> None:
        # An existing project was announced before the folder was named, so
        # there is nothing left to confirm about it here.
        if self.result.existing_project_id:
            self._after_existing_project_ready()
            return
        self._goto_clone_outcome()

    def _goto_checkout_fetch_error(self: _Shell, exc: BaseException) -> None:
        from yoke_cli.config.onboard_wizard_state import _View

        self._goto(
            _View(
                SetupPrompt(
                    key="project.checkout_fetch_error",
                    step=STEP_PROJECT,
                    title="Couldn't fetch the repository.",
                    message=str(exc),
                    detail_lines=tuple(
                        [
                            "Check the repository URL, your GitHub access, and the "
                            "network connection.",
                            "Choosing a different folder starts the fetch again.",
                        ]
                    ),
                    choices=tuple(FETCH_ERROR_ROWS),
                    tone=TONE_ERROR,
                ),
                self._on_checkout_fetch_error,
            )
        )

    def _on_checkout_fetch_error(self: _Shell, choice: str) -> None:
        if choice == "retry":
            self._fetch_checkout()
            return
        self._goto_clone_folder()


__all__ = ["CheckoutFetchFlow", "FETCH_ERROR_ROWS"]
