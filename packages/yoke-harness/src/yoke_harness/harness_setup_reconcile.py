"""Converge machine and registered-folder setup through existing harness owners."""

from __future__ import annotations

import io
import json
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Sequence

from yoke_contracts.machine_config.reader import all_registered_checkouts
from yoke_contracts import harness_unattended_posture as posture
from yoke_contracts.harness_settings_ledger import CLEANUP_FAILED, INSTALL_FAILED, SAVE_FAILED
from yoke_contracts.harness_folder_trust import (
    claude_state_path,
    claude_trust_key,
    codex_path_spellings,
    cursor_trust_file,
)
from yoke_contracts.harness_folder_trust_grant import grant_folder_trust
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.harness_posture_install import configure_harness_unattended_posture
from yoke_contracts.harness_posture_read import posture_findings
from yoke_contracts.machine_skill_agents_install import (
    ensure_skill_and_agents,
    skill_and_agents_ready,
)
from yoke_contracts.machine_config.checkout import (
    main_checkout,
    registered_worktree_paths,
)
from yoke_harness.hooks.machine_hooks import ensure_machine_hooks
from yoke_harness.hooks.machine_hooks_inspect import inspect_machine_hooks

RECOVERY = (
    "Run `yoke doctor run --only harness-setup --fix` after repairing the named file."
)
FAILURES = {"refused", "failed"}


@dataclass(frozen=True)
class HarnessSetupRow:
    target_path: str
    harness_id: str
    facet: str
    outcome: str
    detail: str = ""
    recovery: str = ""

    def line(self) -> str:
        return (
            f"{self.harness_id}: {self.facet} {self.outcome} {self.target_path} "
            f"{self.detail} {self.recovery}"
        ).strip()


@dataclass(frozen=True)
class HarnessSetupResult:
    rows: tuple[HarnessSetupRow, ...]

    @property
    def failed(self) -> bool:
        return any(row.outcome in FAILURES for row in self.rows)

    def payload(self) -> dict:
        return {"rows": [asdict(row) for row in self.rows], "failed": self.failed}

    def lines(self) -> list[str]:
        return [row.line() for row in self.rows]


def _document(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    doc = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError(f"harness_config_malformed: {path}: expected an object")
    return doc


def _folder(path: Path, harness: str) -> tuple[bool, str]:
    if harness == "claude-code":
        target = claude_state_path()
        doc = _document(target)
        projects = doc.get("projects", {})
        key = claude_trust_key(path)
        if not isinstance(projects, dict) or not isinstance(
            projects.get(key, {}), dict
        ):
            raise ValueError(
                f"harness_config_malformed: {target}: projects entry is not an object"
            )
        ready = projects.get(key, {}).get("hasTrustDialogAccepted") is True
    elif harness == "codex":
        target = posture.codex_config_path()
        doc = _document(target)
        projects = doc.get("projects", {})
        missing = [
            key
            for key in codex_path_spellings(path)
            if projects.get(key, {}).get("trust_level") != "trusted"
        ]
        return not missing, f"folder_trust_missing: {target}: {', '.join(missing)}"
    else:
        target = cursor_trust_file(path)
        ready = _document(target).get("workspacePath") == str(path)
    return ready, f"folder_trust_missing: {target}: {path}"


def _posture(harness: str) -> tuple[bool, str]:
    target = posture.managed_config_paths()[harness]
    doc = _document(target)
    for key in ("preferences", posture.CURSOR_SANDBOX_CONTAINER):
        if key in doc and not isinstance(doc[key], dict):
            raise ValueError(
                f"harness_config_malformed: {target}: {key} is not an object"
            )
    if harness == "claude-code":
        target = posture.claude_settings_path()
        settings_doc = _document(target)
        if "permissions" in settings_doc and not isinstance(
            settings_doc["permissions"], dict
        ):
            raise ValueError(
                f"harness_config_malformed: {target}: permissions is not an object"
            )
    findings = posture_findings(harness)
    problems = findings if findings is not None else (f"{target}: no {harness} config",)
    return not problems, f"harness_posture_missing: {'; '.join(problems)}"


def _machine_hooks(harness: str) -> tuple[bool, str]:
    result = next(row for row in inspect_machine_hooks() if row.harness_id == harness)
    reason = (
        "machine_hooks_config_malformed"
        if result.outcome == "malformed"
        else f"machine_hooks_{result.outcome}"
    )
    return result.outcome == "installed", f"{reason}: {result.line()}"


def _skill_agents_output(harness: str) -> str:
    """The install's refusal, or the backups it made of files it replaced."""
    result = ensure_skill_and_agents(harnesses=[harness])
    return result.warning or "; ".join(result.backups)


def _facet(
    target: Path,
    harness: str,
    name: str,
    inspect: Callable,
    write: Callable,
    apply: bool,
    record_matching: bool = False,
    report_output: bool = False,
) -> HarnessSetupRow:
    """*record_matching* runs *write* even when ready, to record a value set unrecorded."""
    try:
        ready, detail = inspect()
        if ready and not (apply and record_matching):
            return HarnessSetupRow(str(target), harness, name, "already_set")
        was_ready, output = ready, ""
        if apply:
            output = str(write() or "")
            if any(reason in output for reason in (CLEANUP_FAILED, SAVE_FAILED)):
                return HarnessSetupRow(str(target), harness, name, "failed", output)
            if record_matching and INSTALL_FAILED in output:  # nothing written or recorded
                return HarnessSetupRow(str(target), harness, name, "refused", output, RECOVERY)
            ready, detail = inspect()
        if was_ready and ready and output in ("", "[]"):
            return HarnessSetupRow(str(target), harness, name, "already_set")
        outcome = "written" if ready else "refused"
        return HarnessSetupRow(
            str(target), harness, name, outcome,
            (output if report_output else "") if ready else f"harness_setup_incomplete: {detail}; {output}",
            "" if ready else RECOVERY,
        )
    except Exception as exc:  # each facet must leave the rest runnable
        return HarnessSetupRow(
            str(target),
            harness,
            name,
            "failed",
            f"harness_state_unwritable_or_malformed: {exc}",
            RECOVERY,
        )


def _targets(paths: Sequence[Path] | None, rows: list[HarnessSetupRow]) -> list[Path]:
    """Return registered checkouts and their lanes, each main checkout first."""
    roots = (
        [Path(path).expanduser().resolve() for path in paths]
        if paths is not None
        else [
            checkout.resolve()
            for checkout in all_registered_checkouts(existing_only=True)
        ]
    )
    targets: dict[Path, Path] = {}
    for root in roots:
        try:
            source = main_checkout(root)
            for path in (
                [root] if paths is not None else registered_worktree_paths(root)
            ):
                targets[path] = source
        except Exception as exc:
            rows.append(
                HarnessSetupRow(
                    str(root),
                    "all",
                    "target_inventory",
                    "failed",
                    f"harness_targets_unavailable: {exc}",
                    RECOVERY,
                )
            )
    ordered = sorted(targets.items(), key=lambda pair: (pair[0] != pair[1], str(pair[0])))
    return [path for path, _source in ordered]


def _walk(paths: Sequence[Path] | None, *, apply: bool) -> HarnessSetupResult:
    rows: list[HarnessSetupRow] = []
    try:
        targets = _targets(paths, rows)
    except Exception as exc:
        targets = []
        rows.append(
            HarnessSetupRow(
                "machine",
                "all",
                "target_inventory",
                "failed",
                f"harness_targets_unavailable: {exc}",
                RECOVERY,
            )
        )
    for harness, spec in HARNESS_MACHINE_HOOKS.items():
        home = spec.home_path()
        if not home.is_dir():
            for target in targets or [home]:
                for facet in (
                    "folder_trust",
                    "posture",
                    "machine_hooks",
                    "skill_agents",
                ):
                    rows.append(
                        HarnessSetupRow(str(target), harness, facet, "skipped_no_home")
                    )
            continue
        for target in targets:
            rows.append(
                _facet(
                    target,
                    harness,
                    "folder_trust",
                    lambda: _folder(target, harness),
                    lambda: grant_folder_trust(target, harnesses=(harness,)),
                    apply,
                )
            )
        rows.append(
            _facet(
                home,
                harness,
                "posture",
                lambda: _posture(harness),
                lambda: configure_harness_unattended_posture(
                    harnesses=(harness,), stream=io.StringIO()
                ),
                apply,
                record_matching=True,
            )
        )
        rows.append(
            _facet(
                home,
                harness,
                "machine_hooks",
                lambda: _machine_hooks(harness),
                lambda: ensure_machine_hooks([harness])[0].line(),
                apply,
            )
        )
        rows.append(_facet(
            home, harness, "skill_agents", lambda: skill_and_agents_ready(harness),
            lambda: _skill_agents_output(harness), apply, record_matching=True, report_output=True,
        ))
    return HarnessSetupResult(tuple(rows))


def inspect_harness_setup(paths: Sequence[Path] | None = None) -> HarnessSetupResult:
    """Inspect the same targets and facets without writing any harness state."""
    return _walk(paths, apply=False)


def reconcile_harness_setup(paths: Sequence[Path] | None = None) -> HarnessSetupResult:
    """Apply every facet, including unattended posture, to installed harnesses."""
    return _walk(paths, apply=True)
