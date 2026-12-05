"""Existing-project detection flows for the full-screen onboard wizard."""

from __future__ import annotations

from runtime.api.cli.install_record_test_support import write_install_record
from runtime.api.cli.onboard_wizard_github_navigation_safety_test_support import (_body_text as _body_text)
from runtime.api.cli.yoke_operations_cli_onboard_wizard_existing_project_test_support import (_configure_origin as _configure_origin)


import asyncio
import json

import pytest

pytest.importorskip("textual")


from yoke_cli.config import existing_project_lookup  # noqa: E402
from yoke_cli.config.onboard_wizard import WizardDefaults  # noqa: E402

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


def test_local_checkout_manifest_project_id_skips_project_setup(
    tmp_path,
    monkeypatch,
) -> None:
    checkout = tmp_path / "externalwebapp"
    (checkout / ".yoke").mkdir(parents=True)
    write_install_record(
        checkout, '{"manifest_schema": 1, "project_id": 37}\n',
        encoding="utf-8",
    )
    _configure_origin(checkout, "example-org/externalwebapp")
    monkeypatch.setattr(
        existing_project_lookup,
        "find_by_project_id",
        lambda **_: existing_project_lookup.ExistingProject(
            id=37,
            slug="externalwebapp",
            name="ExternalWebapp",
            github_repo="example-org/externalwebapp",
            default_branch="main",
            public_item_prefix="EXT",
        ),
    )
    app, spy = make_app()

    async def scenario() -> None:
        async with app.run_test() as pilot:
            await advance_past_path(pilot)
            await pilot.press("down")  # machine github: Skip for now
            await pilot.press("enter")
            await pilot.press("down", "enter")  # project: existing folder
            await type_text(pilot, str(checkout))
            await pilot.press("enter")
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            body = _body_text(app)
            assert "Existing project found: ExternalWebapp." in body
            await pilot.press("down")  # Review details
            await pilot.press("enter")
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            body = _body_text(app)
            assert (
                "Local project metadata matched a Yoke core database project." in body
            )
            assert (
                "Local machine: found project id 37 in install record."
                in body
            )
            assert "Yoke core database: verified project id 37." in body
            await pilot.press("enter")  # continue -> board art
            await skip_hosting(pilot)  # hosting: skip -> Finish
            await pilot.press("enter")  # finish: apply
            await pilot.pause()

    asyncio.run(scenario())

    applied = spy.applied
    assert applied is not None
    assert applied["existing_project_id"] == 37
    assert applied["project_slug"] == "externalwebapp"
    assert applied["project_name"] == "ExternalWebapp"
    assert [v.kind for v in app.result.board_art_variants] == [
        "ASCII",
        "Emoji",
        "Mixed",
    ]


@pytest.mark.parametrize("columns", [40, 80])
def test_stored_checkout_project_id_shows_confirmation_picker(
    tmp_path,
    monkeypatch,
    columns,
) -> None:
    checkout = tmp_path / "externalwebapp"
    checkout.mkdir()
    _configure_origin(checkout, "example-org/externalwebapp")
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                # Saved under the connection this run picks: setup offers
                # only that connection's checkouts.
                "active_env": "prod",
                "connection_projects": {
                    "prod": [{"checkout": str(checkout), "project_id": 37}]
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        existing_project_lookup,
        "find_by_project_id",
        lambda **_: existing_project_lookup.ExistingProject(
            id=37,
            slug="externalwebapp",
            name="ExternalWebapp",
            github_repo="example-org/externalwebapp",
            default_branch="main",
            public_item_prefix="EXT",
        ),
    )
    app, spy = make_app(
        WizardDefaults(
            config_path=str(config),
            env_name="prod",
            api_url="https://api.test",
            token="actor-token",
        )
    )

    async def scenario() -> None:
        async with app.run_test(size=(columns, 32)) as pilot:
            await advance_past_path(pilot)
            await pilot.press("down")  # machine github: Skip for now
            await pilot.press("enter")
            await wait_for_view(pilot, "project.stored_checkout", "SelectionList")
            assert "1 Yoke project already set up on this machine." in _body_text(app)
            assert str(checkout) in _body_text(app)
            await pilot.press("enter")  # stored mapping: reuse checkout
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            body = _body_text(app)
            assert "Existing project found: ExternalWebapp." in body
            await pilot.press("down")  # Review details
            await pilot.press("enter")
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            body = _body_text(app)
            assert "Checkout:" in body
            assert (
                "Local project metadata matched a Yoke core database project." in body
            )
            assert "Local machine: found project id 37 in machine config." in body
            assert "Yoke core database: verified project id 37." in body
            assert str(checkout) in body
            assert "~/code/my-project" not in body
            await pilot.press("enter")  # continue -> board art
            await skip_hosting(pilot)  # hosting: skip -> Finish
            await pilot.press("enter")  # finish: apply
            await pilot.pause()

    asyncio.run(scenario())

    applied = spy.applied
    assert applied is not None
    assert applied["project_checkout"] == str(checkout)
    assert applied["existing_project_id"] == 37
    assert applied["project_slug"] == "externalwebapp"
    assert applied["project_name"] == "ExternalWebapp"
    assert [v.kind for v in app.result.board_art_variants] == [
        "ASCII",
        "Emoji",
        "Mixed",
    ]


def test_existing_project_with_board_art_skips_art_flow(
    tmp_path,
    monkeypatch,
) -> None:
    checkout = tmp_path / "externalwebapp"
    (checkout / ".yoke").mkdir(parents=True)
    write_install_record(
        checkout, '{"manifest_schema": 1, "project_id": 37}\n',
        encoding="utf-8",
    )
    (checkout / ".yoke" / "board-art").write_text("# art\n", encoding="utf-8")
    _configure_origin(checkout, "example-org/externalwebapp")
    monkeypatch.setattr(
        existing_project_lookup,
        "find_by_project_id",
        lambda **_: existing_project_lookup.ExistingProject(
            id=37,
            slug="externalwebapp",
            name="ExternalWebapp",
            github_repo="example-org/externalwebapp",
            default_branch="main",
            public_item_prefix="EXT",
        ),
    )
    app, spy = make_app(
        WizardDefaults(
            config_path=str(tmp_path / "config.json"),
            env_name="prod",
            api_url="https://api.test",
            token="actor-token",
        )
    )

    async def scenario() -> None:
        async with app.run_test() as pilot:
            await advance_past_path(pilot)
            await pilot.press("down")  # machine github: Skip for now
            await pilot.press("enter")
            await pilot.press("down", "enter")  # project: existing folder
            await type_text(pilot, str(checkout))
            await pilot.press("enter")
            await wait_for_view(pilot, "project.existing_found", "SelectionList")
            assert "Existing project found: ExternalWebapp." in _body_text(app)
            await pilot.press("enter")  # continue -> hosting (art already saved)
            await skip_hosting(pilot)  # hosting: skip -> Finish
            await pilot.press("enter")  # finish: apply
            await pilot.pause()

    asyncio.run(scenario())

    applied = spy.applied
    assert applied is not None
    assert applied["existing_project_id"] == 37
    assert app.result.board_art_variants == []
