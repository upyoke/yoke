"""A hosted machine whose local universe is a disposable test database.

The embedded cluster is the only stand-in: birth reports a DSN that names a
disposable test database, and everything else (router, dispatcher, machine
config, locality guard) is real.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.api.cli.project_onboarding_test_helpers import write_https_config
from runtime.api.fixtures import pg_testdb
from yoke_contracts.control_plane_locality import PG_DSN_ENV, PG_DSN_FILE_ENV
from yoke_core.domain import db_backend, local_universe, yoke_connected_env
from yoke_core.domain.handlers.__init_register__ import register_all_handlers
from yoke_core.domain.local_operating_actor import ensure_local_operating_actor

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


__all__ = ["HOSTED", "universe"]
