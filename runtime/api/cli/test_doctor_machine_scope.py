"""Doctor runs machine-scope checks outside every project and names the rest."""

from yoke_contracts.testing.real_home_isolation import set_home

import json
from pathlib import Path

import pytest

from yoke_cli.commands.adapters import doctor, doctor_install, doctor_machine_scope
from yoke_contracts.project_defaults import MissingProjectError
from yoke_core.engines import doctor_https_compose
from yoke_core.engines.doctor_applicability_declarations import machine_scope_slugs

REFUSAL = (
    "project_required: no project given — pass --project P. Accessible projects: alpha."
)


@pytest.fixture
def outside_project(monkeypatch):
    def refuse(project):
        raise MissingProjectError(REFUSAL)

    monkeypatch.setattr(doctor, "required_project_context", refuse)
    monkeypatch.setattr(doctor, "connection_failure", lambda: None)
    monkeypatch.setattr(
        "yoke_contracts.hook_runner.folder_scope.folder_scope", lambda: "unregistered"
    )
    monkeypatch.setattr(
        doctor_https_compose, "local_connection_or_none", lambda c: None
    )


@pytest.fixture
def bare_machine(monkeypatch, tmp_path):
    """A machine with Claude Code installed but no Yoke setup in its home."""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    from yoke_contracts import global_skill_install
    from yoke_contracts.harness_machine_hooks import HarnessMachineHooks
    from yoke_harness import harness_setup_reconcile as setup

    dirs = {"codex": ".codex", "claude-code": ".claude", "cursor": ".cursor"}
    monkeypatch.setattr(
        HarnessMachineHooks,
        "home_path",
        lambda self, environ=None: home / dirs[self.harness_id],
    )
    monkeypatch.setattr(global_skill_install, "user_home", lambda environ=None: home)
    monkeypatch.setattr(setup, "all_registered_checkouts", lambda **kw: [])
    from yoke_core.engines import doctor_hc_harness_setup

    monkeypatch.setattr(
        doctor_hc_harness_setup, "remember_reconcile_result", lambda result: None
    )
    return home


def test_harness_setup_fix_repairs_machine_setup_outside_a_project(
    outside_project, bare_machine, capsys
):
    assert doctor.doctor_run(["--only", "harness-setup", "--json"]) == 1
    capsys.readouterr()

    assert doctor.doctor_run(["--only", "harness-setup", "--fix", "--json"]) == 0

    envelope = json.loads(capsys.readouterr().out)
    [row] = envelope["result"]["results"]
    assert row["severity"] == "PASS"
    assert (bare_machine / ".claude/skills/yoke-global/SKILL.md").is_file()
    settings = json.loads(
        (bare_machine / ".claude/settings.json").read_text(encoding="utf-8")
    )
    from yoke_contracts.hook_shell_command import hook_command_source

    # Windows encodes the hook source for PowerShell; read it back as source.
    sources = [
        hook_command_source(handler["command"])
        for groups in settings["hooks"].values()
        for group in groups
        for handler in group["hooks"]
    ]
    assert any("yoke hook evaluate" in source for source in sources)


def test_project_scope_checks_outside_a_project_are_named_skips(
    outside_project, monkeypatch, capsys
):
    ran = []

    def run_local(*, project, quick, fix, slugs, only):
        assert only == "harness-setup,project-gh-auth"
        ran.append(list(slugs))
        return [
            {"hc": "harness-setup", "name": "setup", "severity": "PASS", "detail": ""}
        ]

    monkeypatch.setattr(doctor_https_compose, "run_local_runtime_checks", run_local)

    code = doctor.doctor_run(["--only", "harness-setup,HC-project-gh-auth", "--json"])

    assert code == 0 and ran == [["harness-setup"]]
    rows = json.loads(capsys.readouterr().out)["result"]["results"]
    skipped = [row for row in rows if row["hc"] == "HC-project-gh-auth"]
    assert skipped and skipped[0]["severity"] == "N/A"
    assert skipped[0]["detail"] == doctor_machine_scope.PROJECT_SKIP_DETAIL


def test_only_project_scope_checks_refuse_and_name_them(outside_project, capsys):
    assert doctor.doctor_run(["--only", "project-gh-auth"]) == 2
    err = capsys.readouterr().err
    assert REFUSAL in err and "project-gh-auth" in err


def test_full_outside_a_project_runs_machine_checks_and_names_project_checks(
    outside_project, monkeypatch, capsys
):
    ran = []

    def run_local(*, project, quick, fix, slugs, only):
        assert only is None
        ran.extend(slugs)
        return []

    monkeypatch.setattr(doctor_https_compose, "run_local_runtime_checks", run_local)

    assert doctor.doctor_run(["--full", "--json"]) == 0

    assert set(ran) == machine_scope_slugs()
    rows = json.loads(capsys.readouterr().out)["result"]["results"]
    assert [row["hc"] for row in rows] == ["HC-project-checks"]


def test_machine_scope_excludes_checks_that_read_a_project():
    machine = machine_scope_slugs()
    assert {"harness-setup", "machine-hooks", "connections"} <= machine
    assert not {"project-gh-auth", "installed-guidance", "install-residue"} & machine


def test_setup_readiness_without_a_project_names_project_install_checks(
    monkeypatch,
):
    def run_local(*, project, quick, fix, slugs, only):
        return [
            {"hc": slug, "name": slug, "severity": "PASS", "detail": ""}
            for slug in slugs
        ]

    monkeypatch.setattr(doctor_https_compose, "run_local_runtime_checks", run_local)

    result = doctor_install.setup_readiness({}, {})

    assert result["ready"]
    skipped = {row["hc"] for row in result["results"] if row["severity"] == "N/A"}
    assert skipped == {
        f"HC-{slug}"
        for slug in doctor_install.install_slugs()
        if slug not in machine_scope_slugs()
    }


@pytest.mark.parametrize("option,expected", [("--quick", "N/A"), ("--full", "N/A"),
                                             ("--session", "FAIL"), ("--install", "N/A")])
def test_session_readiness_outside_a_session(outside_project, monkeypatch, capsys, option, expected):
    from types import SimpleNamespace
    from yoke_core.engines import doctor_install as install, doctor_session
    from yoke_core.engines.doctor_registry import HEALTH_CHECKS

    slugs = set(doctor_session.SESSION_SLUGS)
    monkeypatch.setattr(doctor_https_compose, "HEALTH_CHECKS", [
        hc for hc in HEALTH_CHECKS if hc.slug in slugs
    ])
    for module in (install, doctor_session):
        monkeypatch.setattr(module, "build_actor", lambda: SimpleNamespace(session_id=None))
    code = doctor.doctor_run([option, "--json"])
    assert code == (1 if expected == "FAIL" else 0)
    rows = json.loads(capsys.readouterr().out)["result"]["results"]
    session_rows = [row for row in rows if row["hc"].removeprefix("HC-") in slugs]
    assert len(session_rows) == (1 if option == "--install" else 3)
    hook = next(row for row in session_rows if row["hc"].removeprefix("HC-") == "session-hook-registration")
    assert hook["severity"] == "N/A"
    assert "Folder is unregistered" in hook["detail"]
    assert {row["severity"] for row in session_rows} == ({"N/A", "FAIL"} if expected == "FAIL" else {"N/A"})


@pytest.fixture
def isolated_bare_machine(bare_machine, monkeypatch):
    from yoke_contracts import harness_settings_ledger as ledger
    from yoke_core.engines import doctor_hc_harness_setup

    for key, path in {
        "YOKE_HOME": bare_machine / ".yoke", "YOKE_MACHINE_HOME": bare_machine / ".yoke",
        "USERPROFILE": bare_machine, "XDG_CACHE_HOME": bare_machine / "cache",
        "LOCALAPPDATA": bare_machine / "local", "APPDATA": bare_machine / "roaming",
    }.items():
        assert path.resolve().is_relative_to(bare_machine.parent.resolve())
        monkeypatch.setenv(key, str(path))
    monkeypatch.chdir(bare_machine)
    monkeypatch.setattr(doctor_hc_harness_setup, "connected_state_path", lambda: None)
    assert ledger.ledger_path().resolve().is_relative_to(bare_machine.parent.resolve())

    return bare_machine


@pytest.mark.parametrize("surface", ["doctor", "setup"])
@pytest.mark.parametrize("owner,failure", [
    (owner, failure)
    for owner in ("rules", "global", "skill", "agent")
    for failure in ("save", "flush")
] + [("retired_cleanup", "lock")])
def test_harness_setup_reports_ownership_failures(
    outside_project, isolated_bare_machine, monkeypatch, capsys, surface, owner, failure
):
    from yoke_cli.config import harness_posture_install
    from yoke_contracts import harness_settings_ledger as ledger
    from yoke_contracts import machine_skill_agents_install as agents
    from yoke_contracts.agent_rules_pointer import CLAUDE_PERSONAL_RULES_FILE
    from yoke_core.engines import doctor_hc_harness_setup

    bare_machine = isolated_bare_machine

    harness = "claude-code"
    facet = "skill_agents"
    if owner == "rules":
        target = bare_machine / ".claude" / CLAUDE_PERSONAL_RULES_FILE
        facet = "machine_hooks"
    elif owner == "global":
        (bare_machine / ".claude").rmdir()
        (bare_machine / ".codex").mkdir()
        monkeypatch.setattr(doctor_hc_harness_setup, "codex_home_without_codex", lambda: "")
        target = bare_machine / ".agents" / "skills" / "yoke-global"
        harness, facet = "codex", "global_skill"
    elif owner == "skill":
        target = agents.skill_folder(harness)
    else:
        target = agents.agents_dir(harness) / "yoke-engineer.md"
    assert target.resolve().is_relative_to(bare_machine.resolve())

    if owner == "retired_cleanup":
        def refuse_cleanup(*_):
            raise BlockingIOError("simulated retired-agent ledger lock failure")

        monkeypatch.setattr(agents, "_remove_retired", refuse_cleanup)
        expected = "simulated retired-agent ledger lock failure"
    else:
        entry = (ledger.created_dir_entry(target) if owner in {"global", "skill"}
                 else ledger.created_file_entry(target))
        if failure == "save":
            replace = ledger.os.replace

            def refuse_save(source, path):
                if path == ledger.ledger_path() and entry in json.loads(source.read_text(encoding="utf-8")):
                    raise OSError("simulated ownership save failure")
                return replace(source, path)

            monkeypatch.setattr(ledger.os, "replace", refuse_save)
        else:
            fsync = ledger.os.fsync
            skill_files = agents.skill_files(agents.shipped_tree_root()) if owner == "skill" else {}
            attempted = False

            def refuse_flush(descriptor):
                nonlocal attempted
                ready = target.exists()
                if owner == "global":
                    ready = (target / "SKILL.md").is_file()
                if owner == "skill":
                    ready = all((target / rel).is_file() and (target / rel).read_bytes() == data
                                for rel, data in skill_files.items())
                if not attempted and ready:
                    attempted = True
                    raise OSError("simulated flush failure after the final bytes were written")
                fsync(descriptor)

            monkeypatch.setattr(ledger.os, "fsync", refuse_flush)
        expected = "left without a record"

    if surface == "doctor":
        status = doctor.doctor_run(["--only", "harness-setup", "--fix", "--json"])
        [row] = json.loads(capsys.readouterr().out)["result"]["results"]
        assert status == 1 and row["severity"] == "FAIL"
        detail = row["detail"]
    else:
        result = harness_posture_install.apply_reported()
        [row] = [row for row in result.rows if row.harness_id == harness and row.facet == facet]
        assert result.failed and row.outcome == "failed"
        detail = row.detail

    assert target.exists()
    if owner != "retired_cleanup":
        assert entry not in ledger.read() and str(target) in detail
    assert expected in detail

    if failure == "flush":
        assert attempted and "simulated flush failure" in detail
    if owner == "global":
        assert f"move {target} aside" in detail
        if failure == "save":
            monkeypatch.setattr(ledger.os, "replace", replace)
        else:
            monkeypatch.setattr(ledger.os, "fsync", fsync)
        backup = target.with_name(target.name + "-left-behind")
        target.rename(backup)
        assert doctor.doctor_run(["--only", "harness-setup", "--fix", "--json"]) == 0
        assert (backup / "SKILL.md").is_file() and (target / "SKILL.md").is_file()
        assert entry in ledger.read()


def test_matching_unrecorded_global_skill_retries_through_setup(
    outside_project, isolated_bare_machine, monkeypatch
):
    from yoke_cli.config import onboard_global_skill
    from yoke_contracts import global_skill_install as skill
    from yoke_contracts import harness_settings_ledger as ledger

    folder = skill.shared_skill_dir(isolated_bare_machine)
    entry = ledger.created_dir_entry(folder)
    assert not skill.ensure_global_skill().warning
    with ledger.mutation() as entries:
        entries.remove(entry)

    replace = ledger.os.replace

    def refuse_save(source, path):
        if path == ledger.ledger_path():
            raise OSError("simulated ownership save failure")
        return replace(source, path)

    with monkeypatch.context() as changes:
        changes.setattr(ledger.os, "replace", refuse_save)
        warning = skill.ensure_global_skill().warning
    assert str(folder) in warning and "run `yoke setup` again" in warning
    assert f"move {folder} aside" not in warning
    assert doctor.doctor_run(["--only", "harness-setup", "--fix", "--json"]) == 0
    assert entry not in ledger.read()

    report = {}
    onboard_global_skill.apply(progress=None, report=report)
    assert report["global_skill"]["reason"] == ""
    assert (folder / "SKILL.md").is_file() and entry in ledger.read()
