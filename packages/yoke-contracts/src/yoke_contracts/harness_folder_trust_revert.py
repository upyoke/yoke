"""Select only recorded, unchanged folder trust for one exact checkout."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from yoke_contracts import harness_folder_trust as trust
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_settings_revert import revert_entry


def revert_folder_trust(
    checkout: Path, *, exclusive_reason: str = "", lanes_dir: Path | None = None
) -> list[dict]:
    """Consume successful exact-entry reverts; retain unresolved ownership evidence.

    Entries owned by the checkout or by a lane under ``lanes_dir`` are selected.
    Shared approval posture
    and whole user configuration files are never selected. Older created-file
    records lack content identity and cannot authorize removal. Trust the
    ledger does not record is not Yoke's, so it is neither changed nor reported.
    """
    root = str(checkout.resolve())
    lanes = lanes_dir.expanduser().resolve() if lanes_dir is not None else None
    results = []
    try:
        with ledger.mutation() as entries:
            for entry in list(entries):
                scope = _scope(entry)
                if scope is None:
                    continue
                owner, family = scope
                owner_path = Path(owner).expanduser().resolve()
                if owner_path != checkout.resolve() and not (
                    lanes is not None and owner_path.is_relative_to(lanes)
                ):
                    continue
                if exclusive_reason:
                    results.append(_result(family, "preserved", exclusive_reason, root))
                    continue
                try:
                    if entry["kind"] == "created_file" and Path(entry["file"]).exists():
                        target = Path(entry["file"])
                        if (
                            not entry.get("sha256")
                            or hashlib.sha256(target.read_bytes()).hexdigest()
                            != entry["sha256"]
                        ):
                            results.append(
                                _result(
                                    family,
                                    "preserved",
                                    "trust_modified_or_unproven",
                                    root,
                                )
                            )
                            continue
                    line = revert_entry(entry)
                    if line.startswith("left your setting in place:"):
                        results.append(
                            _result(family, "preserved", "trust_modified", root)
                        )
                    else:
                        entries.remove(entry)
                        _drop_created_folder(entries, entry)
                        results.append(
                            _result(
                                family,
                                "removed" if line else "absent",
                                "owned_exact_entry",
                                root,
                            )
                        )
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    results.append(
                        _result(family, "failed", "trust_unreadable", root, str(exc))
                    )
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        results.append(
            _result("ledger", "failed", "trust_ledger_unreadable", root, str(exc))
        )
    return results


def _drop_created_folder(entries: list, entry: dict) -> None:
    """Remove the per-workspace folder Yoke made for a Cursor trust file, once empty."""
    if entry["kind"] != "created_file":
        return
    folder = ledger.created_parent_dir_entry(Path(entry["file"]).parent)
    if folder in entries and not revert_entry(folder).startswith("kept "):
        entries.remove(folder)


def _scope(entry: dict) -> tuple[str, str] | None:
    kind = entry.get("kind")
    if kind == "codex_trust" and isinstance(entry.get("trust_key"), str):
        return entry["trust_key"], "codex"
    keys = entry.get("keys")
    if (
        kind == "json"
        and isinstance(keys, list)
        and len(keys) == 3
        and keys[0] == trust.CLAUDE_PROJECTS_KEY
        and keys[2] == trust.CLAUDE_TRUST_KEY
    ):
        return keys[1], "claude-code"
    if kind == "created_file":
        target = Path(entry.get("file", ""))
        if target.name != trust.CURSOR_TRUST_FILENAME:
            return None
        # Missing old files need no mutation; their path alone cannot prove a scope.
        if target.is_file():
            payload = json.loads(target.read_text(encoding="utf-8"))
            owner = payload.get("workspacePath") if isinstance(payload, dict) else None
            if isinstance(owner, str):
                return owner, "cursor"
    return None


def _result(
    family: str, status: str, reason: str, checkout: str, detail: str = ""
) -> dict:
    return {
        "harness": family,
        "status": status,
        "reason": reason,
        "checkout": checkout,
        "detail": detail,
        "recovery": (
            "This entry changed after Yoke wrote it, so it stays; edit or remove it in the named harness configuration if you no longer want it."
            if reason.startswith("trust_modified")
            else "Repair the named harness configuration or resolve the named sharing issue, then rerun project uninstall. Never use machine uninstall to resolve project cleanup."
        ),
    }
