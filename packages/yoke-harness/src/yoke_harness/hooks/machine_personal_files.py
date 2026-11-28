"""Personal harness files that carry Yoke's rules pointer and Cursor allowance.

Installed with the machine-wide hooks and refreshed by every hook's self-heal,
because the shipped rules path changes when a release updates. Each harness
declares its channels in ``HarnessMachineHooks.rules_channels``:

* Claude Code reads ``~/.claude/rules/yoke.md`` at launch in every project,
  child agents included. Yoke writes that one file whole and records it (and
  a ``rules`` folder it had to create) in the harness settings ledger, so
  ``yoke uninstall`` removes them. A file there Yoke did not record is never
  overwritten: the result names it and the recovery.
* Cursor reads files outside the workspace only from its sandbox Read
  Allowlist when the Read boundary is ``workspace``. A file-owned list
  replaces the in-app list, and Cursor Desktop's ``terminalAllowlist`` in
  ``~/.cursor/permissions.json`` replaces the in-app terminal list the same
  way (cursor.com/docs/reference/permissions, /reference/sandbox; measured in
  YOK-5677). So Yoke never creates either list: it adds its one entry to a
  list the person already keeps in the file, records it for uninstall, and
  otherwise names the setting to add by hand. Every other key and entry
  stays as it was.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.agent_rules_pointer import (
    CLAUDE_PERSONAL_RULES_CHANNEL,
    CLAUDE_PERSONAL_RULES_FILE,
    CURSOR_SANDBOX_READ_CHANNEL,
    claude_personal_rules_text,
    shipped_rules_path,
)
from yoke_contracts.harness_machine_hooks import HarnessMachineHooks
from yoke_contracts.refusal_recovery import compose_refusal

#: Cursor Desktop's terminal allowlist entry: a prefix matching every command.
CURSOR_TERMINAL_ALLOW_ENTRY = "yoke"
_SANDBOX = ("sandbox.json", ["additionalReadPaths"])
_PERMISSIONS = ("permissions.json", ["terminalAllowlist"])

RULES_MISSING = (
    "Yoke's rules file is missing from this install, so no rules pointer was "
    "written; reinstall Yoke, then run `yoke setup` again"
)


def _write(path: Path, text: str) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.yoke-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _recorded() -> list[dict[str, Any]]:
    try:
        return ledger.read()
    except (OSError, ValueError):
        return []


def _claude_rules(spec: HarnessMachineHooks, env, rules: Path, apply: bool) -> str:
    target = spec.home_path(env) / CLAUDE_PERSONAL_RULES_FILE
    text = claude_personal_rules_text(rules)
    try:
        if target.is_file() and target.read_text(encoding="utf-8") == text:
            return ""
    except (OSError, UnicodeError):
        pass  # unreadable: ownership below decides whether Yoke rewrites it
    if os.path.lexists(target) and ledger.created_file_entry(target) not in _recorded():
        return compose_refusal(
            f"{target} exists and Yoke did not write it, so the Yoke rules pointer is not installed.",
            recovery="move that file aside, then run `yoke setup` again",
        )
    if not apply:
        return f"rules pointer {target} is stale; run `yoke setup` to refresh it"
    created_dir = not target.parent.exists()
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target, text)
    entries = [ledger.created_file_entry(target)]
    if created_dir:
        entries.append(ledger.created_parent_dir_entry(target.parent))
    return "; ".join(filter(None, map(ledger.record, entries)))


def _cursor_list(
    spec: HarnessMachineHooks, env, name: str, keys: list[str], value: str, apply: bool
) -> str:
    target = spec.home_path(env) / name
    setting = f"`{keys[-1]}` in {target}"
    manual = f"if you keep {setting}, add {value!r} to it"
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return f"{target} is not JSON Yoke can edit ({exc}); {manual}"
    items = document.get(keys[-1]) if isinstance(document, dict) else None
    if not isinstance(items, list):
        return ""
    ours = {
        entry.get("value")
        for entry in _recorded()
        if entry.get("kind") == "json_list_item" and entry.get("file") == str(target)
        and entry.get("keys") == keys
    }
    kept = [item for item in items if item == value or item not in ours]
    if value in kept and kept == items:
        return ""
    if not apply:
        return f"{setting} lacks {value!r}; run `yoke setup` to add it"
    document[keys[-1]] = kept if value in kept else [*kept, value]
    _write(target, json.dumps(document, indent=2) + "\n")
    with ledger.mutation() as entries:
        entries[:] = [
            entry for entry in entries
            if not (entry.get("kind") == "json_list_item" and entry.get("file") == str(target)
                    and entry.get("keys") == keys and entry.get("value") != value)
        ]
    return ledger.record(
        {"kind": "json_list_item", "file": str(target), "keys": keys,
         "value": value, "existing_depth": 1}
    ) or ""


def ensure_personal_files(
    spec: HarnessMachineHooks,
    environ: Optional[Mapping[str, str]] = None,
    *,
    apply: bool = True,
) -> list[str]:
    """Converge this harness's personal files; return lines that need a person.

    With ``apply=False`` nothing is written and the lines name what is stale.
    """
    channels = spec.rules_channels
    if spec.harness_id == "cursor":
        allow = _cursor_list(spec, environ, *_PERMISSIONS, CURSOR_TERMINAL_ALLOW_ENTRY, apply)
    else:
        allow = ""
    needs_rules = {CLAUDE_PERSONAL_RULES_CHANNEL, CURSOR_SANDBOX_READ_CHANNEL} & set(channels)
    rules = shipped_rules_path() if needs_rules else None
    lines = [allow]
    if needs_rules and rules is None:
        lines.append(RULES_MISSING)
    elif CLAUDE_PERSONAL_RULES_CHANNEL in channels:
        lines.append(_claude_rules(spec, environ, rules, apply))
    elif CURSOR_SANDBOX_READ_CHANNEL in channels:
        lines.append(_cursor_list(spec, environ, *_SANDBOX, str(rules), apply))
    return [line for line in lines if line]


__all__ = ["CURSOR_TERMINAL_ALLOW_ENTRY", "RULES_MISSING", "ensure_personal_files"]
