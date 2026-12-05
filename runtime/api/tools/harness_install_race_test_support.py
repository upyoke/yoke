"""Race machine harness installs in independent processes on disposable profiles.

Each race mode has its own test file, so the suite splitter places the two
slow races on different shards.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

from yoke_contracts import machine_skill_agents_install as agents
from yoke_contracts.agent_rules_pointer import CLAUDE_PERSONAL_RULES_FILE
from yoke_contracts.harness_global_skill import copy_path, shared_skill_dir

ROUNDS = 60
WORKER = r"""
import sys
from pathlib import Path
from time import monotonic, sleep
from yoke_contracts import global_skill_install as global_skill
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts import machine_skill_agents_install as owner
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_harness.hooks import machine_personal_files as personal

root, harness, release, gate, mode = sys.argv[1:]
spec = HARNESS_MACHINE_HOOKS[harness]
for config in HARNESS_MACHINE_HOOKS.values():
    assert config.home_path().resolve().is_relative_to(Path(root).resolve())
assert global_skill.user_home().resolve() == Path(root).resolve()
for name in owner.HARNESS_PERSONAL_AGENTS:
    assert owner.agents_dir(name).resolve().is_relative_to(Path(root).resolve())
    assert owner.skill_folder(name).resolve().is_relative_to(Path(root).resolve())
assert ledger.ledger_path().resolve().is_relative_to(Path(root).resolve())

if release == "updated":
    skill_files = owner.skill_files
    agent_files = owner.agent_files
    skill_text = global_skill.skill_text
    global_skill.skill_text = lambda: skill_text() + "\n# release update\n"
    personal.shipped_rules_path = lambda: Path(root) / "updated/rules.md"
    owner.skill_files = lambda tree: {
        name: data + b"\n<!-- release update -->\n"
        for name, data in skill_files(tree).items()
    }
    owner.agent_files = lambda harness, tree: {
        name: text + "\n# release update\n"
        for name, text in agent_files(harness, tree).items()
    }

deadline = monotonic() + 20
while not Path(gate).is_file():
    if monotonic() >= deadline:
        raise TimeoutError("test worker start gate did not open")
    sleep(0.001)
warnings = [
    owner.ensure_skill_and_agents(harnesses=[harness]).warning,
    global_skill.ensure_global_skill().warning,
    *personal.ensure_personal_files(spec),
]
print("\n".join(filter(None, warnings)))
if mode == "retry":
    assert owner.skill_and_agents_ready(harness)[0], warnings
    assert global_skill.global_skill_ready(harness)[0], warnings
    assert not personal.ensure_personal_files(spec, apply=False), warnings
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


def _install(profile, harnesses, release, gate, *, mode="install"):
    env = _environment(profile)
    assert profile.resolve().is_relative_to(gate.parent.resolve())
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", WORKER, str(profile), harness, release, str(gate), mode],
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


def _paths(profile, harnesses):
    env = _environment(profile)
    record = Path(env["YOKE_HOME"]) / "harness-settings-written.json"
    recorded = {Path(entry["file"]) for entry in json.loads(record.read_text())} if record.exists() else set()
    targets = {
        shared_skill_dir(profile), copy_path("claude-code", profile),
        profile / ".claude" / CLAUDE_PERSONAL_RULES_FILE,
    }
    for harness in harnesses:
        targets.add(agents.skill_folder(harness, env))
        folder = agents.agents_dir(harness, env)
        targets.update(folder / name for name in agents.agent_files(harness, agents.shipped_tree_root()))
    expected = targets | {
        parent for target in targets for parent in target.parents
        if parent.is_relative_to(profile) and parent not in {
            profile, profile / ".claude", profile / ".codex",
        }
    }
    return expected, recorded


def run_race(tmp_path, update, capsys):
    """Race installs (or updates) for ROUNDS rounds, then retry; assert ownership."""
    unrecorded_rounds = process_errors = retry_errors = warnings = 0
    failures = []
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
        failures += [f"round {index}: {error.strip()[-2000:]}" for status, _, error in results if status]
        warnings += sum(bool(out.strip()) for _, out, _ in results)
        expected, recorded = _paths(profile, harnesses)
        unrecorded_rounds += any(path.exists() and path not in recorded for path in expected)
        for harness in harnesses:
            [(status, out, _)] = _install(
                profile, [harness], release, tmp_path / f"retry-{harness}-{index}", mode="retry",
            )
            retry_errors += bool(status or out.strip())
        expected, recorded = _paths(profile, harnesses)
        retry_errors += any(not path.exists() or path not in recorded for path in expected)
    counts = (
        f"{ROUNDS} rounds: {unrecorded_rounds} with unrecorded paths, "
        f"{process_errors} process errors, {warnings} warnings, {retry_errors} retry errors"
    )
    with capsys.disabled():
        print(counts)
    assert (unrecorded_rounds, process_errors, retry_errors) == (0, 0, 0), "\n".join([counts, *failures[:3]])
