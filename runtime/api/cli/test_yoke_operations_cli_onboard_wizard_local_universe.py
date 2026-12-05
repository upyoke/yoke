"""Wizard coverage for local-universe project discovery and review copy."""

from __future__ import annotations

from runtime.api.cli.install_record_test_support import write_install_record
import asyncio

import pytest

pytest.importorskip("textual")

from textual.widgets import Static  # noqa: E402

from yoke_cli.config import existing_project_lookup  # noqa: E402
from yoke_cli.config import onboard_wizard_steps as steps  # noqa: E402
from yoke_contracts.onboard_destinations import DESTINATION_LOCAL  # noqa: E402
from yoke_cli.config.onboard_wizard import WizardDefaults  # noqa: E402

from runtime.api.cli.onboard_wizard_admin_name_test_helpers import (  # noqa: E402
    enter_admin_name,
)
from runtime.api.cli.onboard_wizard_test_helpers import (  # noqa: E402
    advance_past_path,
    make_app,
    skip_hosting,
    stub_path_doctor,
    type_text,
)
from runtime.api.cli.onboard_wizard_view_test_support import wait_for_view  # noqa: E402


@pytest.fixture(autouse=True)
def _stub_path_doctor(monkeypatch):
    stub_path_doctor(monkeypatch)


def _body_text(app) -> str:
    return " ".join(
        str(widget.render())
        for widget in app.query("#onboard-body Static").results(Static)
    )


def test_local_destination_manifest_project_id_uses_local_universe(
    tmp_path,
    monkeypatch,
) -> None:
    checkout = tmp_path / "externalwebapp"
    (checkout / ".yoke").mkdir(parents=True)
    write_install_record(
        checkout, '{"manifest_schema": 1, "project_id": 37}\n',
        encoding="utf-8",
    )
    local_calls = []

    def fail_hosted_lookup(**_kwargs):
        raise AssertionError("local mode must not use the hosted project lookup")

    def fake_local_lookup(**kwargs):
        local_calls.append(kwargs)
        return existing_project_lookup.ExistingProject(
            id=37,
            slug="externalwebapp",
            name="ExternalWebapp",
            github_repo="",
            default_branch="main",
            public_item_prefix="EXT",
        )

    monkeypatch.setattr(
        existing_project_lookup,
        "find_by_project_id",
        fail_hosted_lookup,
    )
    monkeypatch.setattr(
        existing_project_lookup,
        "find_local_by_project_id",
        fake_local_lookup,
    )
    config = tmp_path / "config.json"
    app, spy = make_app(
        WizardDefaults(
            config_path=str(config),
            destination=DESTINATION_LOCAL,
        )
    )

    async def scenario() -> None:
        async with app.run_test() as pilot:
            await advance_past_path(pilot)
            await wait_for_view(pilot, "connect.local_universe", "SelectionList")
            assert "Your Yoke lives on this machine." in _body_text(app)
            await pilot.press("enter")  # universe summary: Continue
            await wait_for_view(pilot, "connect.admin_name", "Input")
            await enter_admin_name(pilot)
            await wait_for_view(pilot, "github.machine", "SelectionList")
            await pilot.press("down")  # machine github: Skip for now
            await pilot.press("enter")
            await wait_for_view(pilot, "project.mode", "SelectionList")
            await pilot.press("down", "enter")  # project: existing folder
            await wait_for_view(pilot, "project.folder", "Input")
            await type_text(pilot, str(checkout))
            await pilot.press("enter")
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            title = next(
                str(w.render()) for w in app.query(".onboard-title").results(Static)
            )
            body = _body_text(app)
            assert title == "Existing project found: ExternalWebapp."
            await pilot.press("down")  # Review details
            await pilot.press("enter")
            # Review details redraws project.existing_found in place.
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            body = _body_text(app)
            assert (
                "Local project metadata matched a local Yoke database project." in body
            )
            assert "local Yoke database: verified project id 37." in body
            await pilot.press("enter")  # continue -> board art
            await wait_for_view(pilot, "hosting.provider", "SelectionList")
            await skip_hosting(pilot)  # hosting: skip -> Finish
            await wait_for_view(pilot, "review.confirm", "SelectionList")
            await pilot.press("enter")  # finish: apply
            await pilot.pause()

    asyncio.run(scenario())

    assert local_calls == [{"config_path": str(config), "project_id": 37}]
    applied = spy.applied
    assert applied is not None
    assert applied["destination"] == DESTINATION_LOCAL
    assert applied["existing_project_id"] == 37
    assert applied["project_slug"] == "externalwebapp"


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("create", "Create this machine's local Yoke universe under ~/.yoke"),
        ("verify", "Verify this machine's existing local Yoke universe under ~/.yoke"),
        (
            "unavailable",
            "Check this machine's local Yoke universe connection under ~/.yoke",
        ),
    ],
)
def test_local_universe_review_line(target: str, expected: str) -> None:
    assert steps._friendly_line("local-universe-init", target) == expected
