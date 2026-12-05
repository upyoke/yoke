"""Doctor reports setup facets, live relay failures, and calls shared fix."""

from yoke_contracts.testing.real_home_isolation import set_home

from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_core.engines import doctor_hc_harness_setup as doctor
from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector
from yoke_harness.harness_setup_reconcile import HarnessSetupResult, HarnessSetupRow


@pytest.fixture(autouse=True)
def _connected(monkeypatch):
    monkeypatch.setattr(doctor, "connected_state_path", lambda: Path("relay-state.json"))


def test_inspect_fix_and_relay_failure(monkeypatch):
    missing = HarnessSetupResult(
        (
            HarnessSetupRow(
                "repo", "codex", "folder_trust", "refused", "missing", "repair"
            ),
        )
    )
    ready = HarnessSetupResult(
        (HarnessSetupRow("repo", "codex", "folder_trust", "already_set"),)
    )
    monkeypatch.setattr(doctor, "inspect_harness_setup", lambda: missing)
    monkeypatch.setattr(doctor, "reconcile_harness_setup", lambda: ready)
    monkeypatch.setattr(doctor, "codex_home_without_codex", lambda: "")
    monkeypatch.setattr(
        doctor, "installed_machine_hooks", lambda: [SimpleNamespace(harness_id="codex")]
    )
    monkeypatch.setattr(doctor, "remember_reconcile_result", lambda result: None)
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[-1].result == "FAIL"
    assert "missing" in rec.results[-1].detail and "--fix" in rec.results[-1].detail
    doctor.hc_harness_setup(None, DoctorArgs(fix=True), rec)
    assert rec.results[-1].result == "PASS"


def test_live_failure_is_reported_without_an_earlier_stored_failure(
    monkeypatch, tmp_path
):
    """The relay stored one lane refusal; a later live pass fails for another
    reason. Doctor names only the live row and its recovery; the record stays."""
    from yoke_harness import session_relay_harness_reconcile as relay

    lane = tmp_path / "lane"
    root = _codex_machine(monkeypatch, tmp_path, [lane])
    monkeypatch.setattr(doctor, "connected_state_path", lambda: tmp_path / "relay.json")
    _write_hooks(lane)
    stored = relay.reconcile_on_change(now=100)["failure"]
    assert "source checkout exposes no Codex hooks file" in str(stored)

    _write_hooks(root)  # the lane's stored reason is gone; trust is now missing
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    detail = rec.results[-1].detail
    assert rec.results[-1].result == "FAIL"
    assert f"hook_trust refused {root}" in detail and "--fix" in detail
    assert "relay_last_reconcile_failed" not in detail
    assert "source checkout exposes no Codex hooks file" not in detail
    assert relay.read_reconcile_state()["failure"] == stored


def test_no_homes_is_not_applicable(monkeypatch):
    monkeypatch.setattr(doctor, "inspect_harness_setup", lambda: HarnessSetupResult(()))
    monkeypatch.setattr(doctor, "installed_machine_hooks", lambda: [])
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[0].result == "N/A"


def test_orphan_codex_home_reports_recovery(monkeypatch, tmp_path):
    monkeypatch.setattr(
        doctor,
        "installed_machine_hooks",
        lambda: [SimpleNamespace(harness_id="codex", home_path=lambda: tmp_path)],
    )
    monkeypatch.setattr(doctor, "resolve_native_cli", lambda name: None)
    monkeypatch.setattr(
        doctor, "probe_surface", lambda surface: SimpleNamespace(verdict="missing")
    )
    assert "codex_home_without_codex" in doctor.codex_home_without_codex()
    assert "otherwise open Codex once" in doctor.codex_home_without_codex()


def test_prompting_harness_names_shared_setup_repair(monkeypatch, tmp_path):
    from yoke_contracts.harness_machine_hooks import HarnessMachineHooks
    from yoke_harness import harness_setup_reconcile as setup

    home = tmp_path / ".codex"
    home.mkdir()
    config = home / "config.toml"
    config.write_text(
        'approval_policy = "on-request"\nsandbox_mode = "workspace-write"\n'
    )
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setattr(
        HarnessMachineHooks,
        "home_path",
        lambda self, environ=None: (
            home if self.harness_id == "codex" else tmp_path / self.harness_id
        ),
    )
    monkeypatch.setattr(setup, "all_registered_checkouts", lambda **kw: [])
    monkeypatch.setattr(doctor, "codex_home_without_codex", lambda: "")
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[0].result == "FAIL"
    assert "approval_policy" in rec.results[0].detail
    assert "yoke doctor run --only harness-setup --fix" in rec.results[0].detail
    assert config.read_text().startswith('approval_policy = "on-request"')


def test_unobserved_codex_app_does_not_prove_an_orphan_home(monkeypatch, tmp_path):
    monkeypatch.setattr(
        doctor,
        "installed_machine_hooks",
        lambda: [SimpleNamespace(harness_id="codex", home_path=lambda: tmp_path)],
    )
    monkeypatch.setattr(doctor, "resolve_native_cli", lambda name: None)
    for verdict in ("ok", "error", "timeout", "unsupported"):
        monkeypatch.setattr(
            doctor, "probe_surface", lambda surface: SimpleNamespace(verdict=verdict)
        )
        assert doctor.codex_home_without_codex() == ""


HOOKS = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}


def _codex_machine(monkeypatch, tmp_path, targets):
    """Real setup writers over an isolated Codex home; returns its checkout."""
    from yoke_contracts.harness_machine_hooks import HarnessMachineHooks
    from yoke_harness import harness_setup_reconcile as setup
    from yoke_harness import session_relay_harness_reconcile as relay

    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    dirs = {"codex": ".codex", "claude-code": ".claude", "cursor": ".cursor"}
    monkeypatch.setattr(
        HarnessMachineHooks,
        "home_path",
        lambda self, environ=None: home / dirs[self.harness_id],
    )
    root = tmp_path / "checkout"
    for path in (root, *targets):
        path.mkdir(exist_ok=True)
    monkeypatch.setattr(setup, "all_registered_checkouts", lambda **kw: [root])
    monkeypatch.setattr(setup, "main_checkout", lambda path: root)
    monkeypatch.setattr(setup, "registered_worktree_paths", lambda path: [root, *targets])
    monkeypatch.setattr(relay, "state_path", lambda: tmp_path / "relay.json")
    monkeypatch.setattr(doctor, "codex_home_without_codex", lambda: "")
    return root


def _write_hooks(checkout: Path) -> Path:
    import json

    hooks = checkout / ".codex/hooks.json"
    hooks.parent.mkdir(exist_ok=True)
    hooks.write_text(json.dumps(HOOKS))
    return hooks


def _codex_rows(result, facet):
    return {r.target_path: r for r in result.rows if r.harness_id == "codex" and r.facet == facet}


def test_setup_apply_reports_ready_after_relay_ran_before_scaffold(
    monkeypatch, tmp_path
):
    """The relay reconciles a just-registered checkout before the installer
    writes the main checkout's `.codex/hooks.json`; a lane that already carries
    the file is one-sided and refuses, and the installer's pass completes setup."""
    from yoke_harness import harness_setup_reconcile as setup
    from yoke_harness import session_relay_harness_reconcile as relay

    lane = tmp_path / "lane"
    root = _codex_machine(monkeypatch, tmp_path, [lane])
    _write_hooks(lane)

    early = relay.reconcile_on_change(now=100)
    [refusal] = [
        row for row in early["failure"]["rows"] if row["outcome"] == "refused"
    ]
    assert (refusal["target_path"], refusal["facet"]) == (str(lane), "hook_trust")
    assert "source checkout exposes no Codex hooks file" in refusal["detail"]
    assert f"yoke project install` in {root}" in refusal["recovery"]

    _write_hooks(root)
    applied = setup.reconcile_harness_setup()
    assert not applied.failed
    assert {p: r.outcome for p, r in _codex_rows(applied, "hook_trust").items()} == {
        str(root): "written", str(lane): "written",
    }
    again = setup.reconcile_harness_setup()
    assert {r.outcome for r in _codex_rows(again, "hook_trust").values()} == {"already_set"}

    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[-1].result == "PASS", rec.results[-1].detail
    assert relay.read_reconcile_state()["failure"] == early["failure"]


def test_machine_only_checkout_and_lane_pass_without_project_hook_trust(
    monkeypatch, tmp_path
):
    """With no project hooks file anywhere there is nothing to trust, while folder
    trust and machine hooks are still reconciled for the checkout and its lane."""
    from yoke_harness import harness_setup_reconcile as setup

    lane = tmp_path / "lane"
    root = _codex_machine(monkeypatch, tmp_path, [lane])

    assert not setup.reconcile_harness_setup().failed
    inspected = setup.inspect_harness_setup()
    assert _codex_rows(inspected, "hook_trust") == {}
    assert set(_codex_rows(inspected, "folder_trust")) == {str(root), str(lane)}
    assert [r.outcome for r in _codex_rows(inspected, "machine_hooks").values()] == [
        "already_set"
    ]
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[-1].result == "PASS", rec.results[-1].detail
    assert "Errno" not in rec.results[-1].detail

    # A dangling lane file is not confirmed absent, so its trust is still checked.
    (lane / ".codex").mkdir()
    (lane / ".codex/hooks.json").symlink_to(tmp_path / "missing.json")
    rows = _codex_rows(setup.inspect_harness_setup(), "hook_trust")
    assert set(rows) == {str(lane)} and rows[str(lane)].outcome in setup.FAILURES


def test_main_only_project_hooks_skip_a_fresh_lane_without_the_file(
    monkeypatch, tmp_path
):
    """A fresh lane runs machine-wide hooks only; the main checkout's own file
    is still trusted and checked as its own target."""
    from yoke_harness import harness_setup_reconcile as setup

    lane = tmp_path / "lane"
    root = _codex_machine(monkeypatch, tmp_path, [lane])
    _write_hooks(root)

    applied = setup.reconcile_harness_setup()
    assert not applied.failed, applied.lines()
    assert set(_codex_rows(applied, "hook_trust")) == {str(root)}
    assert set(_codex_rows(applied, "folder_trust")) == {str(root), str(lane)}
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(), rec)
    assert rec.results[-1].result == "PASS", rec.results[-1].detail

    # A path lstat cannot confirm absent is not skipped.
    real_lstat = Path.lstat

    def unknown(self, *args, **kwargs):
        if self == lane / ".codex/hooks.json":
            raise PermissionError("denied")
        return real_lstat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", unknown)
    assert not setup._no_project_hooks(lane)
    assert setup._no_project_hooks(tmp_path / "elsewhere")


def _ready(monkeypatch, recorded: list) -> None:
    ready = HarnessSetupResult(
        (HarnessSetupRow("repo", "codex", "folder_trust", "already_set"),)
    )
    monkeypatch.setattr(doctor, "reconcile_harness_setup", lambda: ready)
    monkeypatch.setattr(doctor, "codex_home_without_codex", lambda: "")
    monkeypatch.setattr(
        doctor, "installed_machine_hooks", lambda: [SimpleNamespace(harness_id="codex")]
    )
    monkeypatch.setattr(
        doctor, "remember_reconcile_result", lambda result: recorded.append(("remember", result))
    )


def test_configured_fix_records_relay_standing(monkeypatch):
    recorded: list = []
    _ready(monkeypatch, recorded)
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(fix=True), rec)
    assert rec.results[-1].result == "PASS"
    assert [kind for kind, _ in recorded] == ["remember"]
    assert "no Yoke connection" not in rec.results[-1].detail


def test_unconnected_fix_keeps_the_local_verdict_and_skips_relay_state(monkeypatch):
    recorded: list = []
    _ready(monkeypatch, recorded)
    monkeypatch.setattr(doctor, "connected_state_path", lambda: None)
    rec = RecordCollector()
    doctor.hc_harness_setup(None, DoctorArgs(fix=True), rec)
    assert rec.results[-1].result == "PASS"
    assert recorded == []
    assert "no Yoke connection is selected, so relay standing was not recorded" in (
        rec.results[-1].detail
    )


def test_connected_state_path_is_none_only_without_a_selected_connection(monkeypatch, tmp_path):
    from yoke_contracts.machine_config import runtime
    from yoke_contracts.machine_config.schema_connections import MachineConfigContractError
    from yoke_harness import session_relay_harness_reconcile as relay

    def unconfigured(*_a, **_k):
        raise MachineConfigContractError("active env is not configured")

    monkeypatch.setattr(runtime, "active_connection", unconfigured)
    assert relay.connected_state_path() is None
    monkeypatch.setattr(runtime, "active_connection", lambda *_a, **_k: {"name": "prod"})
    monkeypatch.setattr(relay, "relay_state_dir", lambda: tmp_path)
    assert relay.connected_state_path() == tmp_path / relay.STATE_FILE
