"""A machine CLI update moves only the CLI; registered checkouts are untouched."""

from types import SimpleNamespace

from yoke_cli.config import self_update


def test_already_current_update_runs_nothing_in_checkouts(monkeypatch):
    target = SimpleNamespace(
        version="1.0.0", channel="stable", base_url="https://example.test"
    )
    monkeypatch.setattr(
        self_update.install_binding,
        "require_packaged_install",
        lambda _: {"version": "1.0.0"},
    )
    monkeypatch.setattr(self_update.shutil, "which", lambda _: "/updated/yoke")
    monkeypatch.setattr(
        self_update.distribution,
        "recorded",
        lambda: {"channel": "stable", "origin": target.base_url},
    )
    monkeypatch.setattr(
        self_update.release_target, "channel_release_target", lambda **_: target
    )
    monkeypatch.setattr(
        self_update.relay_service_upkeep, "converge_relays", lambda **_: []
    )

    def no_subprocess(*args, **kwargs):
        raise AssertionError(f"yoke update ran a command: {args}")

    monkeypatch.setattr(self_update.subprocess, "run", no_subprocess)
    result = self_update.run_update()
    assert result["already_current"]
    assert result["relay_services"] == []
    assert "project_refresh" not in result
