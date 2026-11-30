"""Install, self-heal, inspect and remove Yoke's machine-wide hooks.

One owner for every harness, with the personal rules-pointer files of
:mod:`yoke_harness.hooks.machine_personal_files`: it reads the per-harness facts from
:mod:`yoke_contracts.harness_machine_hooks` and the entry shapes from
:mod:`yoke_contracts.machine_hooks_render`. Setup, project install and
refresh, the per-hook self-heal and uninstall call it; doctor reads through
:mod:`yoke_harness.hooks.machine_hooks_inspect`.

It never creates a harness home (a missing home means the harness is not
installed here), never overwrites a config it cannot parse, and keeps every
entry and key it did not write. Yoke's entries go last in each event list so
the positions of a person's own handlers, which Codex trust is keyed by, do
not move.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from yoke_contracts.harness_settings_ledger import INSTALL_FAILED, SAVE_FAILED
from yoke_contracts.harness_machine_hooks import (
    HARNESS_MACHINE_HOOKS,
    HarnessMachineHooks,
)
from yoke_contracts.machine_skill_agents_install import ensure_skill_and_agents
from yoke_contracts.refusal_recovery import compose_refusal

from yoke_contracts.machine_hooks_render import (
    is_machine_hook_entry,
    render_user_hook_entries,
)

INSTALLED = "installed"
UNCHANGED = "unchanged"
REMOVED = "removed"
DELETED = "deleted"
ABSENT = "absent"
MALFORMED = "machine_hooks_config_malformed"
TRUST_FAILED = "machine_hooks_trust_failed"


def not_installed(spec: HarnessMachineHooks) -> str:
    return f"{spec.harness_id.removesuffix('-code')}_not_installed"


@dataclass(frozen=True)
class MachineHookResult:
    """What one harness's user config ended as, with any recovery step."""

    harness_id: str
    path: str
    outcome: str
    detail: str = ""
    personal_failure: str = ""

    @property
    def failed(self) -> bool:
        return self.outcome in (MALFORMED, TRUST_FAILED)

    def line(self) -> str:
        action = _REMOVAL_TEXT.get(self.outcome, f"{self.outcome} {{}}")
        text = f"{self.harness_id}: {action.format(self.path)}"
        return f"{text} ({self.detail})" if self.detail else text


# Removal outcomes say whether the file survived, not just that entries left it.
_REMOVAL_TEXT = {
    REMOVED: "removed Yoke hooks from {} (file kept)",
    DELETED: "deleted {} (Yoke created it; nothing else was in it)",
    ABSENT: "no Yoke hooks in {}",
}


class MachineHooksError(RuntimeError):
    """A user config could not be changed; the message names the recovery."""


def specs_for(harnesses: Optional[Iterable[str]]) -> list[HarnessMachineHooks]:
    ids = list(HARNESS_MACHINE_HOOKS) if harnesses is None else list(harnesses)
    return [HARNESS_MACHINE_HOOKS[harness_id] for harness_id in ids]


def malformed_detail(path: Path, reason: str) -> str:
    return compose_refusal(
        f"{path} is not a hook config Yoke can edit: {reason}.",
        recovery="fix or move the file, then run `yoke setup` again",
    )


def load_user_config(path: Path) -> tuple[Optional[dict[str, Any]], str]:
    """Return ``(document, malformed_reason)``; a missing file is ``({}, "")``."""
    if not path.exists():
        return {}, ""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, str(exc)
    if not isinstance(document, dict):
        return None, "the top level is not a JSON object"
    hooks = document.get("hooks", {})
    if not isinstance(hooks, dict) or any(
        not isinstance(value, list) for value in hooks.values()
    ):
        return None, "`hooks` is not an object of event lists"
    return document, ""


def _without_machine_entries(
    spec: HarnessMachineHooks, hooks: Mapping[str, list]
) -> dict[str, list]:
    kept: dict[str, list] = {}
    for event, entries in hooks.items():
        remaining = [
            entry for entry in entries if not is_machine_hook_entry(entry, spec)
        ]
        if remaining or not entries:
            kept[event] = remaining
    return kept


def _render(spec: HarnessMachineHooks, document: dict[str, Any]) -> dict[str, Any]:
    updated = dict(document)
    hooks = _without_machine_entries(spec, document.get("hooks", {}))
    for event, entries in render_user_hook_entries(spec).items():
        hooks[event] = [*hooks.get(event, []), *entries]
    if spec.harness_id == "cursor":
        updated["version"] = int(updated.get("version") or 1)
    updated["hooks"] = hooks
    return updated


def is_current(spec: HarnessMachineHooks, document: Mapping[str, Any]) -> bool:
    """Yoke's entries match the rendered set, wherever they sit in each list.

    Formatting and a person's own entries are not Yoke's to normalize, so a
    file that already holds exactly the rendered entries is never rewritten.
    """
    rendered = render_user_hook_entries(spec)
    hooks = document.get("hooks", {})
    for event in {*hooks, *rendered}:
        mine = [e for e in hooks.get(event, []) if is_machine_hook_entry(e, spec)]
        if mine != rendered.get(event, []):
            return False
    return spec.harness_id != "cursor" or document.get("version") == 1


def _text(document: Mapping[str, Any]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _write(path: Path, text: str) -> None:
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.yoke-", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def owned_command_check(spec: HarnessMachineHooks):
    return lambda command: is_machine_hook_entry({"command": command}, spec)


def _trust(
    spec: HarnessMachineHooks, environ: Optional[Mapping[str, str]], *, prune: bool
) -> str:
    """Bring Codex trust in line with the user file; return a failure detail."""
    if spec.trust != "codex_trusted_hash":
        return ""
    from yoke_contracts.codex_hook_trust_toml import CodexHookTrustStoreError
    from yoke_contracts.codex_user_hook_trust import (
        mint_user_hook_trust,
        prune_user_hook_trust,
    )

    hooks_path = spec.trust_config_path(environ)
    config_path = spec.home_path(environ) / "config.toml"
    try:
        if prune:
            prune_user_hook_trust(hooks_path, config_path)
        else:
            mint_user_hook_trust(
                hooks_path, config_path, is_owned=owned_command_check(spec)
            )
    except CodexHookTrustStoreError as exc:
        return compose_refusal(
            f"Codex hook trust was not written: {exc}.",
            recovery=f"fix {config_path}, then run `yoke setup` again",
        )
    return ""


def ensure_harness(
    spec: HarnessMachineHooks,
    environ: Optional[Mapping[str, str]] = None,
    *,
    trust_when_unchanged: bool = True,
) -> MachineHookResult:
    """Converge one harness's user config with the rendered expectation."""
    path = spec.user_config_path(environ)
    if not spec.home_path(environ).is_dir():
        return MachineHookResult(spec.harness_id, str(path), not_installed(spec))
    document, reason = load_user_config(path)
    if document is None:
        return MachineHookResult(spec.harness_id, str(path), MALFORMED, malformed_detail(path, reason))
    outcome = UNCHANGED if path.is_file() and is_current(spec, document) else INSTALLED
    unrecorded = ""
    if outcome == INSTALLED:
        existed = path.is_file()
        _write(path, _text(_render(spec, document)))
        unrecorded = _record_created(path, existed, "hooks" in document)
    if outcome == INSTALLED or trust_when_unchanged:
        failure = _trust(spec, environ, prune=False)
        if failure:
            return MachineHookResult(spec.harness_id, str(path), TRUST_FAILED, failure)
    from yoke_harness.hooks.machine_personal_files import ensure_personal_files
    personal = ensure_personal_files(spec, environ)
    failure = next((line for line in personal if line.startswith((INSTALL_FAILED, SAVE_FAILED))), "")
    notes = "; ".join(filter(None, [unrecorded, *personal]))
    return MachineHookResult(spec.harness_id, str(path), outcome, notes, failure)


def _record_created(path: Path, existed: bool, had_hooks: bool) -> str:
    """Record the file and ``hooks`` object Yoke created, for uninstall."""
    from yoke_contracts import harness_settings_ledger as ledger

    entries = [] if existed else [ledger.json_container_entry(path, [])]
    if not had_hooks:
        entries.append(ledger.json_container_entry(path, ["hooks"]))
    return "; ".join(line for line in map(ledger.record, entries) if line)


def _created_by_yoke(path: Path) -> bool:
    """Whether the ledger records that Yoke created *path*; unknown keeps the file."""
    from yoke_contracts import harness_settings_ledger as ledger

    try:
        return ledger.json_container_entry(path, []) in ledger.read()
    except (OSError, ValueError):
        return False


def ensure_machine_hooks(
    harnesses: Optional[Iterable[str]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> list[MachineHookResult]:
    """Install the machine-wide hooks for every installed harness."""
    return [ensure_harness(spec, environ) for spec in specs_for(harnesses)]


def ensure_machine_hooks_for_executor(executor: str, *, hook: str) -> None:
    """Per-hook self-heal, plus skill and agents at session start; never blocks."""
    try:
        from yoke_contracts.executor_labels import canonical_harness_id

        spec = HARNESS_MACHINE_HOOKS.get(canonical_harness_id(executor))
        if spec is None:
            return
        result = ensure_harness(spec, trust_when_unchanged=False)
        skill = ensure_skill_and_agents(harnesses=[spec.harness_id]).warning if hook.lower() == "sessionstart" else ""
        detail = "; ".join(filter(None, [result.detail if result.failed else result.personal_failure, skill]))
    except Exception as exc:  # noqa: BLE001 — hook transport must stay open
        detail = f"machine-wide hooks were not checked: {exc}"
    if detail:
        from yoke_contracts.hook_diagnostics import format_hook_diagnostic

        sys.stderr.write(format_hook_diagnostic(hook, detail) + "\n")


def remove_machine_hooks(
    environ: Optional[Mapping[str, str]] = None,
) -> list[MachineHookResult]:
    """Strip Yoke's entries from every user config.

    A file Yoke created is deleted once nothing else is left in it; a file
    that existed before keeps its own content, such as an empty ``hooks``.
    """
    results: list[MachineHookResult] = []
    for spec in specs_for(None):
        path = spec.user_config_path(environ)
        document, reason = load_user_config(path) if path.is_file() else (None, "")
        if document is None and not reason:
            results.append(MachineHookResult(spec.harness_id, str(path), ABSENT))
            continue
        if document is None:
            results.append(
                MachineHookResult(
                    spec.harness_id,
                    str(path),
                    MALFORMED,
                    malformed_detail(path, reason),
                )
            )
            continue
        hooks = document.get("hooks", {})
        kept = _without_machine_entries(spec, hooks)
        if kept == hooks:
            results.append(MachineHookResult(spec.harness_id, str(path), ABSENT))
            continue
        remaining = {
            key: value
            for key, value in document.items()
            if key not in ("hooks", "version")
        }
        if not any(kept.values()) and not remaining and _created_by_yoke(path):
            path.unlink()
            outcome = DELETED
        else:
            _write(path, _text({**document, "hooks": kept}))
            outcome = REMOVED
        failure = _trust(spec, environ, prune=True)
        results.append(
            MachineHookResult(
                spec.harness_id,
                str(path),
                TRUST_FAILED if failure else outcome,
                failure,
            )
        )
    return results


__all__ = [
    "MachineHookResult",
    "MachineHooksError",
    "ensure_harness",
    "ensure_machine_hooks",
    "ensure_machine_hooks_for_executor",
    "is_current",
    "load_user_config",
    "malformed_detail",
    "not_installed",
    "owned_command_check",
    "remove_machine_hooks",
    "specs_for",
]
