"""Local Setup works when the command started on a hosted connection.

The router marks a command remote from the connection active when it starts.
Setup then makes ``local`` active, so calls that resolve to that universe must
open its database while everything else stays refused. These tests keep the
real router, dispatcher, bundle resolution and guard. The embedded cluster is
the only stand-in: its DSN names a disposable test database.
"""

from __future__ import annotations

from yoke_contracts.project_contract.install_manifest import install_manifest_path
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.api.cli.project_onboarding_test_helpers import (
    run_git,
    write_https_config,
)
from runtime.api.fixtures import pg_testdb
from yoke_cli import main as cli
from yoke_cli.config import (
    existing_project_lookup,
    local_universe_setup,
    onboard_project_prefixes,
    path_doctor,
    setup_facts_summary,
    writer,
)
from yoke_cli.project_install import transport as install_transport
from yoke_cli.transport import dispatcher
from yoke_cli.transport import https as https_transport
from yoke_contracts.api.function_call import FunctionCallResponse, TargetRef
from yoke_contracts.control_plane_locality import (
    PG_DSN_ENV,
    PG_DSN_FILE_ENV,
    RemoteControlPlaneConnectionError,
    local_authority_is_pinned,
    remote_control_plane,
    remote_control_plane_active,
)
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.onboard_destinations import DESTINATION_LOCAL
from yoke_core.domain import db_backend, local_universe, yoke_connected_env
from yoke_core.domain.handlers.__init_register__ import register_all_handlers
from yoke_core.domain.local_operating_actor import ensure_local_operating_actor

LOCAL = local_universe_setup.LOCAL_ENV
HOSTED = "prod"


@pytest.fixture()
def universe(tmp_path: Path):
    """A hosted machine whose unpinned local universe is a disposable database."""
    register_all_handlers()
    with pg_testdb.test_database() as conn, pytest.MonkeyPatch.context() as patch:
        actor_id, _seeded = ensure_local_operating_actor(conn, name="Test Person")
        conn.commit()
        dsn = db_backend.resolve_pg_dsn()
        config = write_https_config(tmp_path, "hosted-token")
        for name in (PG_DSN_ENV, PG_DSN_FILE_ENV, "YOKE_ENV"):
            patch.delenv(name, raising=False)
        patch.setenv("YOKE_MACHINE_HOME", str(config.parent))
        # Resolve the database from that temporary config, as a real run does.
        patch.setenv(yoke_connected_env.PYTEST_ENABLE_ENV, "1")
        patch.setattr(
            local_universe,
            "birth",
            lambda **_kwargs: {
                "born": False,
                "repaired": False,
                "dsn": dsn,
                "human_actor_id": actor_id,
                "org": {},
                "cluster": {},
            },
        )
        yield SimpleNamespace(conn=conn, config=config, dsn=dsn, actor_id=actor_id)


def _add_local_connection(universe, *, activate: bool) -> None:
    with remote_control_plane():
        local_universe_setup.run_local_init(
            activate=activate, config_path=str(universe.config)
        )


def _project_id(universe) -> int:
    row = universe.conn.execute("SELECT id FROM projects ORDER BY id LIMIT 1")
    return int(row.fetchone()[0])


def _list_projects(**route):
    return dispatcher.call_dispatcher(
        function_id="projects.list",
        target=TargetRef(kind="global"),
        payload={"fields": ["id"]},
        **route,
    )


def _refuses_direct_open() -> bool:
    with pytest.raises(RemoteControlPlaneConnectionError):
        db_backend.connect()
    return remote_control_plane_active()


def test_hosted_to_local_setup_creates_and_installs_the_project(
    universe, tmp_path, monkeypatch, capsys, stub_onboard_session_relay
) -> None:
    monkeypatch.setattr(path_doctor, "supported_startup_files", lambda _home: ())
    monkeypatch.setattr(path_doctor, "update_shell", lambda: "already configured")
    monkeypatch.setattr(
        path_doctor,
        "verify_fresh_login",
        lambda *_a, **_k: [path_doctor.ToolResolution("yoke", "/tmp/bin/yoke")],
    )
    hosted_before = json.loads(universe.config.read_text())["connections"][HOSTED]
    checkout = tmp_path / "local-checkout"
    checkout.mkdir()
    run_git(checkout, "init", "--initial-branch", "main")

    rc = cli.main(
        [
            "setup", "--local", "--non-interactive", "--quick", "--yes", "--json",
            "--admin-name", "Test Person",
            "--project-mode", "local-checkout",
            "--checkout", str(checkout),
            "--project-slug", "switched",
            "--project-name", "Switched",
            "--default-branch", "main",
            "--public-item-prefix", "SWT",
            "--github-adoption", "disabled",
        ]
    )

    captured = capsys.readouterr()
    assert rc == 0, captured.err
    report = json.loads(captured.out)
    assert report["machine_registry"]["registered"] is True, report
    machine = universe.conn.execute(
        "SELECT machine_id FROM machines WHERE machine_id=%s",
        (report["machine_registry"]["machine_id"],),
    ).fetchone()
    assert machine is not None
    project = universe.conn.execute(
        "SELECT id FROM projects WHERE slug=%s", ("switched",)
    ).fetchone()
    assert report["project_onboarding"]["project"]["id"] == project[0]
    assert install_manifest_path(checkout).is_file()
    saved = json.loads(universe.config.read_text())
    assert saved["active_env"] == LOCAL
    assert saved["connections"][HOSTED] == hosted_before
    assert remote_control_plane_active() is False


def test_local_lookups_reach_the_local_database_while_hosted_is_active(
    universe,
) -> None:
    _add_local_connection(universe, activate=False)
    assert machine_config.active_connection()["env"] == HOSTED
    project_id = _project_id(universe)

    with remote_control_plane():
        holders = onboard_project_prefixes.read_holders(
            SimpleNamespace(
                destination=DESTINATION_LOCAL, config_path=universe.config
            ),
            lambda: None,
        )
        project = existing_project_lookup.find_local_by_project_id(
            config_path=universe.config, project_id=project_id
        )
        assert _refuses_direct_open()

    assert holders
    assert project.id == project_id
    assert project.public_item_prefix.upper() in holders


def test_agent_project_read_reaches_the_local_database_after_the_switch(
    universe, tmp_path
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    project_id = _project_id(universe)

    with remote_control_plane():
        local_universe_setup.run_local_init(
            activate=True, config_path=str(universe.config)
        )
        # Agent mode reads by checkout; the explicit project is that binding.
        setup = setup_facts_summary.read_project(checkout, project=project_id)
        assert _refuses_direct_open()

    # This line comes from a successful read, never from a refusal.
    assert setup["lines"][0].startswith("Setup: no saved run"), setup


def test_hosted_call_still_relays_under_the_remote_mark(
    universe, monkeypatch
) -> None:
    relayed: list[tuple[str, bool]] = []

    def relay(request, connection, **_kwargs):
        relayed.append((connection.env, remote_control_plane_active()))
        return FunctionCallResponse(
            success=True,
            function=request.function,
            version=request.version,
            request_id=request.request_id,
            result={},
        )

    monkeypatch.setattr(https_transport, "relay_https", relay)
    _add_local_connection(universe, activate=False)

    with remote_control_plane():
        assert _list_projects().success
        writer.set_active_env(LOCAL, path=universe.config)
        assert _list_projects(relay_env=HOSTED).success

    assert relayed == [(HOSTED, True), (HOSTED, True)]


def _stub_dispatch(seen: list[bool], error: BaseException | None):
    def dispatch(request):
        seen.append(remote_control_plane_active())
        if error is not None:
            raise error
        return FunctionCallResponse(
            success=True,
            function=request.function,
            version=request.version,
            request_id=request.request_id,
            result={},
        )

    return dispatch


@pytest.mark.parametrize("error", [None, ValueError("broken"), KeyboardInterrupt()])
def test_dispatch_restores_the_mark(universe, error) -> None:
    _add_local_connection(universe, activate=True)
    seen: list[bool] = []

    with remote_control_plane():
        if isinstance(error, KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                _list_projects(_local_dispatch=_stub_dispatch(seen, error))
        else:
            response = _list_projects(_local_dispatch=_stub_dispatch(seen, error))
            assert response.success is (error is None)
        assert _refuses_direct_open()

    assert len(seen) == 1
    assert remote_control_plane_active() is False


@pytest.mark.parametrize("fails", [False, True])
def test_local_postgres_env_restores_the_mark_and_unpins(universe, fails) -> None:
    _add_local_connection(universe, activate=True)
    connection = machine_config.active_connection(universe.config)

    def run() -> None:
        with install_transport._local_postgres_env(
            connection,
            universe.config,
            dsn_env=PG_DSN_ENV,
            dsn_file_env=PG_DSN_FILE_ENV,
        ):
            assert local_authority_is_pinned()
            if fails:
                raise ValueError("bundle failed")

    with remote_control_plane():
        if fails:
            with pytest.raises(ValueError, match="bundle failed"):
                run()
        else:
            run()
        assert not local_authority_is_pinned()
        assert _refuses_direct_open()
    assert remote_control_plane_active() is False


def test_local_only_dispatch_keeps_the_mark(universe) -> None:
    _add_local_connection(universe, activate=True)
    seen: list[bool] = []

    with remote_control_plane():
        _list_projects(local_only=True, _local_dispatch=_stub_dispatch(seen, None))

    assert seen == [True]
