"""Run machine harness installs in independent processes on disposable profiles."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from yoke_contracts import machine_skill_agents_install as agents

ROUNDS = 60
WORKER = """
import sys
from pathlib import Path
from yoke_contracts import machine_skill_agents_install as owner

root, harness, release, gate = sys.argv[1:]
for spec in owner.HARNESS_PERSONAL_AGENTS:
    assert owner.agents_dir(spec).resolve().is_relative_to(Path(root).resolve())
from yoke_contracts import harness_settings_ledger as ledger
assert ledger.ledger_path().resolve().is_relative_to(Path(root).resolve())

if release == "updated":
    skill_files = owner.skill_files
    agent_files = owner.agent_files
    owner.skill_files = lambda tree: {
        name: data + b"\\n<!-- release update -->\\n"
        for name, data in skill_files(tree).items()
    }
    owner.agent_files = lambda harness, tree: {
        name: text + "\\n# release update\\n"
        for name, text in agent_files(harness, tree).items()
    }

from time import monotonic, sleep
deadline = monotonic() + 20
while not Path(gate).is_file():
    if monotonic() >= deadline:
        raise TimeoutError("test worker start gate did not open")
    sleep(0.001)
result = owner.ensure_skill_and_agents(harnesses=[harness])
print(result.warning)
"""


def _environment(profile):
    # Keep source module resolution and Windows system libraries. No ambient
    # machine config, project, harness redirect, user cache, or credentials.
    env = {
        key: os.environ[key]
        for key in ("PATH", "PYTHONPATH", "SYSTEMROOT", "WINDIR")
        if key in os.environ
    }
    env.update({
        "HOME": str(profile),
        "USERPROFILE": str(profile),
        "YOKE_HOME": str(profile / ".yoke"),
        "YOKE_MACHINE_HOME": str(profile / ".yoke"),
        "CODEX_HOME": str(profile / ".codex"),
        "CLAUDE_CONFIG_DIR": str(profile / ".claude"),
        "XDG_CONFIG_HOME": str(profile / "config"),
        "XDG_CACHE_HOME": str(profile / "cache"),
        "LOCALAPPDATA": str(profile / "local"),
        "APPDATA": str(profile / "roaming"),
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    return env


def _install(profile, harnesses, release, gate):
    env = _environment(profile)
    assert profile.resolve().is_relative_to(gate.parent.resolve())
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", WORKER, str(profile), harness, release, str(gate)],
            cwd=profile, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for harness in harnesses
    ]
    gate.touch()
    try:
        return [
            (worker.returncode, out, err)
            for worker in workers
            for out, err in [worker.communicate(timeout=30)]
        ]
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()


def _unrecorded(profile, harnesses):
    env = _environment(profile)
    record = Path(env["YOKE_HOME"]) / "harness-settings-written.json"
    paths = {record["file"] for record in json.loads(record.read_text())} if record.exists() else set()
    targets = {agents.skill_folder(harness, env) for harness in harnesses}
    for harness in harnesses:
        targets.update(agents.agents_dir(harness, env).glob("*"))
    return {path for path in targets if path.exists() and str(path) not in paths}


@pytest.mark.parametrize("update", [False, True], ids=["install", "update"])
def test_overlapping_harness_writes_keep_ownership(tmp_path, update, capsys):
    unrecorded_rounds = process_errors = retry_errors = warnings = 0
    harnesses = ["claude-code"] if update else ["codex", "claude-code"]
    for index in range(ROUNDS):
        profile = tmp_path / f"profile {index}"
        for name in (".claude", ".codex"):
            (profile / name).mkdir(parents=True)
        if update:
            [(status, _, error)] = _install(
                profile, harnesses, "original", tmp_path / f"setup-{index}",
            )
            assert status == 0, error
        release = "updated" if update else "original"
        results = _install(
            profile, harnesses * (2 if update else 1), release, tmp_path / f"race-{index}",
        )
        process_errors += sum(status != 0 for status, _, _ in results)
        warnings += sum(bool(out.strip()) for _, out, _ in results)
        unrecorded_rounds += bool(_unrecorded(profile, harnesses))
        for harness in harnesses:
            [(status, out, _)] = _install(
                profile, [harness], release, tmp_path / f"retry-{harness}-{index}",
            )
            retry_errors += bool(status or out.strip() or _unrecorded(profile, [harness]))
    counts = (
        f"{ROUNDS} rounds: {unrecorded_rounds} with unrecorded paths, "
        f"{process_errors} process errors, {warnings} warnings, {retry_errors} retry errors"
    )
    with capsys.disabled():
        print(counts)
    assert (unrecorded_rounds, process_errors, retry_errors) == (0, 0, 0), counts
