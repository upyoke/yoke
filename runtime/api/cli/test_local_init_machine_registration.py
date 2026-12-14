"""`yoke init --local` registers this machine in the local universe.

The relay polls as the local operating actor and its first poll asks the
registry for this machine, so init owns registration. These tests keep the
real router, dispatcher, machine config and registry; only the embedded
cluster is a disposable test database.
"""

from __future__ import annotations

import json

import pytest

from runtime.api.cli.local_universe_pg_test_support import (
    HOSTED,
    universe as universe,
)
from yoke_cli import main as cli
from yoke_cli.config import local_universe_setup
from yoke_cli.transport import https as https_transport
from yoke_contracts.control_plane_locality import remote_control_plane
from yoke_contracts.machine_config.runtime import machine_id as read_machine_id
from yoke_core.domain.handlers.session_relay import _require_active_machine
from yoke_harness.session_relay_poll_health import connection_recovery

LOCAL = local_universe_setup.LOCAL_ENV


def _init(universe, *, activate: bool) -> dict:
    # The router marks a command remote when a hosted connection is active.
    with remote_control_plane():
        return local_universe_setup.run_local_init(
            activate=activate, config_path=str(universe.config)
        )


def _owner(universe, machine: str):
    universe.conn.rollback()
    row = universe.conn.execute(
        "SELECT owner_actor_id FROM machines WHERE machine_id=%s", (machine,)
    ).fetchone()
    return None if row is None else row[0]


def _forget_machine(universe, machine: str) -> None:
    universe.conn.rollback()
    universe.conn.execute("DELETE FROM machines WHERE machine_id=%s", (machine,))
    universe.conn.commit()


@pytest.mark.parametrize("activate", [True, False])
def test_init_registers_this_machine_as_the_operating_actor(universe, activate) -> None:
    report = _init(universe, activate=activate)
    machine = read_machine_id(universe.config)

    # The gate the relay's first poll (relay.claim) applies.
    _require_active_machine(
        universe.conn, machine_id=machine, actor_id=universe.actor_id
    )
    assert _owner(universe, machine) == universe.actor_id
    assert report["machine_registry"]["registered"] is True, report
    assert report["machine_registry"]["machine_id"] == machine


def test_rerun_registers_a_machine_whose_row_is_missing(universe) -> None:
    _init(universe, activate=True)
    machine = read_machine_id(universe.config)
    _forget_machine(universe, machine)
    assert _owner(universe, machine) is None

    report = _init(universe, activate=True)

    assert report["machine_registry"]["registered"] is True, report
    assert _owner(universe, machine) == universe.actor_id


def test_init_without_activate_registers_on_local_only(universe, monkeypatch) -> None:
    hosted_before = json.loads(universe.config.read_text())["connections"][HOSTED]
    token_file = universe.config.parent / "prod.token"
    token_before = token_file.read_text(encoding="utf-8")

    def refuse_relay(request, connection, **_kwargs):
        raise AssertionError(f"{request.function} relayed to {connection.env}")

    monkeypatch.setattr(https_transport, "relay_https", refuse_relay)
    report = _init(universe, activate=False)

    saved = json.loads(universe.config.read_text())
    assert saved["active_env"] == HOSTED
    assert saved["connections"][HOSTED] == hosted_before
    assert token_file.read_text(encoding="utf-8") == token_before
    assert report["machine_registry"]["registered"] is True, report
    assert _owner(universe, read_machine_id(universe.config)) == universe.actor_id


def test_machine_show_on_local_finds_the_registered_machine(universe, capsys) -> None:
    _init(universe, activate=False)
    capsys.readouterr()

    rc = cli.main(["--env", LOCAL, "machine", "show", "--json"])

    captured = capsys.readouterr()
    assert rc == 0, captured.err
    record = json.loads(captured.out)["result"]["machine"]
    assert record["machine_id"] == read_machine_id(universe.config)
    assert record["owner_actor_id"] == universe.actor_id


def test_registration_refusal_fails_init_with_its_recovery(
    universe, monkeypatch
) -> None:
    from yoke_cli.config import local_universe_machine

    monkeypatch.setattr(
        local_universe_machine,
        "register_this_machine",
        lambda *_a, **_k: {
            "machine_id": "m-1",
            "registered": False,
            "reason": "machine_retired: machine m-1 is retired",
        },
    )

    with pytest.raises(
        local_universe_setup.LocalUniverseSetupError,
        match=r"local_machine_registration_failed: .*machine_retired.*yoke init --local",
    ):
        _init(universe, activate=True)


def test_unregistered_poll_recovery_names_registration() -> None:
    text = connection_recovery("machine_unregistered")

    assert "restore" not in text.lower()
    assert "credential" not in text.lower()
    assert "not registered" in text
    assert "yoke init --local" in text
    assert "yoke machine register" in text


def _remove_local(capsys) -> str:
    capsys.readouterr()
    rc = cli.main(["connection", "remove", LOCAL])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    return captured.out


def test_connection_remove_reports_a_kept_record_only_when_registered(
    universe, capsys
) -> None:
    _init(universe, activate=False)
    machine = read_machine_id(universe.config)

    output = _remove_local(capsys)

    assert f"{machine} stays registered on {LOCAL}" in output, output


def test_connection_remove_on_an_unregistered_machine_claims_no_record(
    universe, capsys
) -> None:
    _init(universe, activate=False)
    machine = read_machine_id(universe.config)
    _forget_machine(universe, machine)

    output = _remove_local(capsys)

    assert "stays registered" not in output, output
    assert f"{machine} is not registered on {LOCAL}" in output, output
