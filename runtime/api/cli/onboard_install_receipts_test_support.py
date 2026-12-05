"""Shared setup for tests of the setup install receipts."""

import json

from yoke_cli.config import (
    onboard_apply_report,
    onboard_install_receipts as receipts,
)
from yoke_cli.config import project_publication_destination as destination
from yoke_cli.project_install import runner

from runtime.api.cli.project_install_git_test_support import (
    bind_bundle,
    remote_world,
)


def setup_read_only(tmp_path, monkeypatch):
    """Install into a read-only-source checkout under a recorded setup run."""
    world = remote_world(tmp_path)
    bind_bundle(monkeypatch)
    from yoke_cli.project_install import harness_machine_persist

    monkeypatch.setattr(
        harness_machine_persist, "persist_harness_report", lambda *args: None
    )
    monkeypatch.setattr(runner, "sync_local_snapshot_for_write", lambda **kwargs: {})
    writer = onboard_apply_report.ApplyReportWriter.start(
        {},
        {
            "project_checkout": str(world.checkout),
            "env_name": "test",
            "project_default_branch": "main",
            "config_path": str(tmp_path / "config.json"),
        },
    )
    from runtime.api.cli.project_publication_settings_test_support import (
        seed_project,
    )

    seed_project(world.checkout)
    destination.prevent_push(world.checkout)
    with receipts.recording(writer):
        install = runner.install(world.checkout, project_id=7)
        receipts.record_installed(world.checkout)
    writer.payload = json.loads(writer.path.read_text())
    return world, writer, install
