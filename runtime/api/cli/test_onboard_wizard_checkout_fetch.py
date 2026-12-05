"""How the wizard fetches the repository during the Project step."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_cli.config import onboard_wizard_flow_checkout_fetch as fetch
from yoke_cli.config import project_onboard_clone
from yoke_cli.config.project_onboard_support import ProjectOnboardError
from yoke_cli.config.setup_run_facts import RunFacts


class _FetchShell(fetch.CheckoutFetchFlow):
    """A wizard shell that runs the checking worker inline."""

    def __init__(self, checkout: Path, remote: str, *, project_id=None) -> None:
        self.result = SimpleNamespace(
            config_path=str(checkout.parent / "config.json"),
            api_url="https://yoke.example",
            project_checkout=str(checkout),
            project_remote_url=remote,
            existing_project_id=project_id,
            machine_github_api_url=None,
        )
        self._run_facts = RunFacts()
        self.views: list = []
        self.outcome_visits = 0
        self.existing_project_visits = 0
        self.folder_visits = 0

    def _run_checking(self, *, work, on_success, on_error, **_kwargs) -> None:
        try:
            on_success(work())
        except Exception as exc:  # noqa: BLE001 - mirrors the worker's routing
            on_error(exc)

    def _goto(self, view) -> None:
        self.views.append(view)

    def _goto_clone_outcome(self) -> None:
        self.outcome_visits += 1

    def _after_existing_project_ready(self) -> None:
        self.existing_project_visits += 1

    def _goto_clone_folder(self) -> None:
        self.folder_visits += 1


def _stub_clone(monkeypatch) -> list[Path]:
    cloned: list[Path] = []

    def clone(target, remote_url, **_kwargs):
        cloned.append(Path(target))
        return False

    monkeypatch.setattr(
        project_onboard_clone,
        "resumable_clone_with_machine_access",
        clone,
    )
    monkeypatch.setattr(fetch, "github_connected", lambda _result: False)
    return cloned


def test_wizard_fetches_the_repository_then_asks_the_clone_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "buzz"
    cloned = _stub_clone(monkeypatch)
    shell = _FetchShell(root, "https://github.com/acme/buzz.git")

    shell._fetch_checkout()

    assert cloned == [root]
    assert shell.views == []
    assert shell.outcome_visits == 1


def test_wizard_continues_an_existing_project_after_the_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_clone(monkeypatch)
    shell = _FetchShell(tmp_path / "buzz", "https://github.com/acme/buzz.git", project_id=7)

    shell._fetch_checkout()

    assert shell.existing_project_visits == 1
    assert shell.outcome_visits == 0


def test_wizard_offers_another_folder_when_the_fetch_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args, **_kwargs):
        raise ProjectOnboardError("remote refused the clone")

    monkeypatch.setattr(
        project_onboard_clone,
        "resumable_clone_with_machine_access",
        fail,
    )
    monkeypatch.setattr(fetch, "github_connected", lambda _result: False)
    shell = _FetchShell(tmp_path / "buzz", "https://github.com/acme/buzz.git")

    shell._fetch_checkout()
    assert shell.views[0].prompt.key == "project.checkout_fetch_error"
    shell._on_checkout_fetch_error("choose-folder")

    assert shell.folder_visits == 1
    assert shell.outcome_visits == 0
