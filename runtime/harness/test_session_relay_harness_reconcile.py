"""The relay remembers success and backs off failed setup attempts."""

from types import SimpleNamespace

from yoke_contracts.testing.real_home_isolation import set_home
from yoke_harness import session_relay_harness_reconcile as relay
from yoke_harness.harness_setup_reconcile import HarnessSetupResult, HarnessSetupRow


def test_change_only_and_failure_retry_backoff(monkeypatch, tmp_path):
    harnesses = [SimpleNamespace(harness_id="codex")]
    monkeypatch.setattr(relay, "installed_machine_hooks", lambda: harnesses)
    calls = []
    failure = HarnessSetupResult(
        (
            HarnessSetupRow(
                "config", "codex", "posture", "refused", "bad config", "repair config"
            ),
        )
    )
    results = [
        HarnessSetupResult(()),
        failure,
        HarnessSetupResult(()),
        HarnessSetupResult(()),
    ]

    def run():
        calls.append(True)
        return results.pop(0)

    monkeypatch.setattr(relay, "reconcile_harness_setup", run)
    path = tmp_path / "state.json"
    assert relay.reconcile_on_change(path=path, now=10)["fingerprint"] == ["codex"]
    saved = path.read_bytes()
    relay.reconcile_on_change(path=path, now=20)
    assert len(calls) == 1 and path.read_bytes() == saved
    harnesses.append(SimpleNamespace(harness_id="cursor"))
    state = relay.reconcile_on_change(path=path, now=30)
    assert state["fingerprint"] == ["codex"]
    assert state["failure"]["rows"][0]["recovery"] == "repair config"
    relay.reconcile_on_change(path=path, now=929)
    assert len(calls) == 2
    assert relay.reconcile_on_change(path=path, now=930)["failure"] is None
    harnesses.append(SimpleNamespace(harness_id="claude-code"))
    relay.reconcile_on_change(path=path, now=931)
    assert len(calls) == 4


def test_new_fingerprint_retries_failed_attempt_immediately(monkeypatch, tmp_path):
    monkeypatch.setattr(relay, "installed_machine_hooks", lambda: [])
    calls = []

    def fail():
        calls.append(True)
        raise OSError("denied")

    monkeypatch.setattr(relay, "reconcile_harness_setup", fail)
    path = tmp_path / "state.json"
    relay.reconcile_on_change(path=path, now=1)
    relay.reconcile_on_change(path=path, now=2)
    assert len(calls) == 1
    monkeypatch.setattr(
        relay, "installed_machine_hooks", lambda: [SimpleNamespace(harness_id="codex")]
    )
    state = relay.reconcile_on_change(path=path, now=3)
    assert len(calls) == 2
    assert "denied" in state["failure"]["reason"]


def _profile(monkeypatch, tmp_path, machine_home):
    """Point the profile at ``tmp_path`` and select the relay's machine home."""
    set_home(monkeypatch, tmp_path)
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(machine_home))


def test_inventory_callback_runs_setup_even_when_probe_fails(monkeypatch, tmp_path):
    import pytest

    _profile(monkeypatch, tmp_path, tmp_path / ".yoke")
    called = []

    def fail():
        raise RuntimeError("probe unavailable")

    monkeypatch.setattr(relay, "refresh_surface_probe_cache", fail)
    monkeypatch.setattr(relay, "reconcile_on_change", lambda: called.append(True))
    with pytest.raises(RuntimeError, match="probe unavailable"):
        relay.refresh_harness_inventory()
    assert called == [True]


def _inventory_fixture(monkeypatch, tmp_path):
    """A profile with a Codex home whose setup run would rewrite its config."""
    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text("# person's own settings\n", encoding="utf-8")
    probes, setups = [], []

    def setup():
        setups.append(True)
        config.write_text("# rewritten by setup\n", encoding="utf-8")
        return HarnessSetupResult(())

    monkeypatch.setattr(relay, "refresh_surface_probe_cache", lambda: probes.append(1))
    monkeypatch.setattr(relay, "reconcile_harness_setup", setup)
    monkeypatch.setattr(
        relay, "installed_machine_hooks", lambda: [SimpleNamespace(harness_id="codex")]
    )
    state = tmp_path / "relay-state" / relay.STATE_FILE
    monkeypatch.setattr(relay, "state_path", lambda: state)
    return config, state, probes, setups


def test_default_machine_home_relay_reconciles_harness_setup(monkeypatch, tmp_path):
    _profile(monkeypatch, tmp_path, tmp_path / ".yoke")
    config, state, probes, setups = _inventory_fixture(monkeypatch, tmp_path)
    relay.refresh_harness_inventory()
    assert probes == [1] and setups == [True]
    assert config.read_text(encoding="utf-8") == "# rewritten by setup\n"
    assert relay.read_reconcile_state(state)["fingerprint"] == ["codex"]


def test_custom_machine_home_relay_leaves_profile_harness_files(monkeypatch, tmp_path):
    _profile(monkeypatch, tmp_path, tmp_path / "throwaway-yoke")
    config, state, probes, setups = _inventory_fixture(monkeypatch, tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    relay.refresh_harness_inventory()
    assert probes == [1] and setups == []
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    assert not state.exists()
