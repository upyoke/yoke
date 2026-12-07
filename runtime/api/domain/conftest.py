"""Fixtures shared by the tests in this directory.

``deploy_seams`` and ``gate_conn`` live here rather than in a helper module
because pytest resolves fixtures by name from a conftest; importing one into
each test module instead shadows the parameter it is requested by.
"""

from __future__ import annotations

import pytest

from yoke_core.domain import deploy_ephemeral
from runtime.api.domain.deploy_ephemeral_test_support import (
    Tracker,
    env,
    policy,
)


@pytest.fixture
def deploy_seams(monkeypatch):
    """Mock every non-runner seam so command plans drive the assertions."""
    tracker = Tracker()
    monkeypatch.setattr(deploy_ephemeral, "load_ephemeral_policy", lambda p: policy())
    monkeypatch.setattr(
        deploy_ephemeral,
        "resolve_deploy_environment",
        lambda p, e: env(),
    )
    monkeypatch.setattr(
        deploy_ephemeral, "aws_capability_env", lambda p, r: {"AWS": "1"}
    )
    monkeypatch.setattr(
        deploy_ephemeral,
        "ensure_origin_running",
        lambda runner, env, aws_env, emit: None,
    )
    monkeypatch.setattr(
        deploy_ephemeral,
        "wait_ssh_reachable",
        lambda runner, env, emit: None,
    )
    monkeypatch.setattr(
        deploy_ephemeral,
        "ensure_image_in_registry",
        lambda runner, env, aws_env, repo_path, tag, emit: f"reg/yoke-core:{tag}",
    )
    monkeypatch.setattr(
        deploy_ephemeral,
        "wait_container_healthy",
        lambda runner, env, name, emit: None,
    )
    monkeypatch.setattr(
        deploy_ephemeral,
        "render_webapp_template",
        lambda _root, relative, values: f"rendered:{relative}",
    )
    monkeypatch.setattr(deploy_ephemeral, "track", tracker)
    monkeypatch.setattr(
        deploy_ephemeral, "recorded_candidate", tracker.recorded_candidate
    )
    monkeypatch.setattr(deploy_ephemeral, "emit_ephemeral_event", lambda *a, **k: None)
    return tracker


@pytest.fixture
def gate_conn(tmp_path, monkeypatch):
    """A full-schema test universe for the lifecycle gate tests."""
    from runtime.api.fixtures.file_test_db import connect_test_db, init_test_db

    with init_test_db(tmp_path) as path:
        monkeypatch.setenv("YOKE_DB", path)
        conn = connect_test_db(path)
        try:
            yield conn
        finally:
            conn.close()


@pytest.fixture
def recorded_harness_clis(monkeypatch):
    """Capture tests about other steps record fixed harness CLI versions."""
    from yoke_harness import golden_harness_clis
    from yoke_contracts.test_machine_types import HostActionResult

    versions = {"claude-code": "2.1.300", "codex": "0.163.0", "cursor": "2026.10.16"}
    monkeypatch.setattr(
        golden_harness_clis,
        "record_golden_harness_clis",
        lambda control, destination: HostActionResult(
            True, {"harness_cli_versions": versions}
        ),
    )


@pytest.fixture
def hosted_prod_connection(monkeypatch):
    """Walk as a controller connected to hosted production.

    A shell-preconfigured baseline installs the release this connection's
    distribution publishes, so a walk that reaches it needs one.
    """
    from yoke_contracts.api_urls import HOSTED_PROD_API_URL
    from yoke_contracts.machine_config import reader as machine_config

    monkeypatch.setattr(
        machine_config, "active_connection", lambda: {"api_url": HOSTED_PROD_API_URL}
    )
