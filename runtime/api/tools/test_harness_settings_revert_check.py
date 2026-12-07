"""A check revert reports exactly what the real revert does and writes nothing.

Folder trust is granted through the real installer pass into a temp home.
Each recorded entry (Claude's JSON trust key, Codex's trust table, Cursor's
trust file and the folder Yoke made for it) is first reverted with
``check=True``, which must leave every file and the ledger unchanged, then
for real: both must return the same line, whether the entry still holds
Yoke's value or the operator changed it since.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from yoke_contracts import harness_folder_trust as trust
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_folder_trust_grant import grant_folder_trust
from yoke_contracts.harness_settings_revert import revert_entry
from yoke_contracts.testing.real_home_isolation import set_home

KINDS = ["json", "codex_trust", "created_file", "created_parent_dir"]


def _snapshot(base: Path) -> dict[str, str]:
    return {
        path.relative_to(base).as_posix(): (
            "dir"
            if path.is_dir()
            else hashlib.sha256(path.read_bytes()).hexdigest()
        )
        for path in sorted(base.rglob("*"))
    }


@pytest.fixture
def granted(tmp_path, monkeypatch) -> tuple[Path, Path, list[dict]]:
    home = tmp_path / "home"
    home.mkdir()
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    trust.claude_state_path().write_text('{"projects": {}, "signIn": "keep"}')
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text('# personal\nmodel = "keep"\n')
    trust.cursor_projects_root().mkdir(parents=True)
    checkout = tmp_path / "repo"
    checkout.mkdir()
    grant_folder_trust(checkout)
    entries = ledger.read()
    assert set(KINDS) <= {entry["kind"] for entry in entries}
    return home, checkout, entries


def _revert_both_ways(base: Path, entries: list[dict]) -> list[tuple[str, str]]:
    """Check then revert each entry, leaves before what holds them, as uninstall does."""
    last = ("json_container", "created_parent_dir")
    ordered = sorted(
        entries,
        key=lambda entry: last.index(entry["kind"]) + 1 if entry["kind"] in last else 0,
    )
    lines = []
    for entry in ordered:
        before = _snapshot(base)
        checked = revert_entry(entry, check=True)
        assert _snapshot(base) == before, entry["kind"]
        lines.append((entry["kind"], checked, revert_entry(entry)))
    return lines


def test_check_matches_reverting_yokes_own_values(tmp_path, granted):
    _home, _checkout, entries = granted

    lines = _revert_both_ways(tmp_path, entries)

    for kind, checked, real in lines:
        assert checked == real, kind
        assert real.startswith(("removed", "restored")), (kind, real)
    assert ledger.read() == entries  # Reverting an entry leaves the ledger to its caller.


def test_check_matches_keeping_what_the_operator_changed(tmp_path, granted):
    _home, checkout, entries = granted
    state = json.loads(trust.claude_state_path().read_text())
    state["projects"][trust.claude_trust_key(checkout)][trust.CLAUDE_TRUST_KEY] = "mine"
    trust.claude_state_path().write_text(json.dumps(state))
    codex = Path.home() / ".codex/config.toml"
    codex.write_text(
        codex.read_text().replace('trust_level = "trusted"', 'trust_level = "untrusted"')
    )
    folder = trust.cursor_trust_file(checkout).parent
    (folder / "notes.txt").write_text("mine\n")

    reverted = _revert_both_ways(tmp_path, entries)

    assert all(checked == real for _kind, checked, real in reverted), reverted
    lines = {kind: (checked, real) for kind, checked, real in reverted if kind in KINDS}
    assert lines["json"][1].startswith("left your setting in place:")
    assert lines["codex_trust"][1].startswith("left your setting in place:")
    assert lines["created_parent_dir"][1].startswith("kept ")
    assert (folder / "notes.txt").is_file()
