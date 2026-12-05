"""The Git boundary project install, refresh and uninstall never cross.

They change no index entry, HEAD, ref, remote or tracked file. A path Git
tracks belongs to the project's history, including a Yoke file an earlier
install committed, so every layer reads it and leaves it alone. Files the run
creates stay untracked, and the clone's own exclude file keeps them out of
``git status``.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.refusal_recovery import compose_refusal

from yoke_cli.project_install import checkout_gate

REPORT_KEY = "tracked_paths_preserved"


class TrackedPaths:
    """The checkout's tracked paths, read once per run."""

    def __init__(self, paths: Iterable[str] = ()):
        self.paths = frozenset(paths)

    @classmethod
    def read(cls, root: Path) -> "TrackedPaths":
        """Read ``git ls-files``; a checkout that is not Git tracks nothing."""
        if not checkout_gate.is_git_checkout(root):
            return cls()
        listed = checkout_gate.run_git(root, "ls-files", "-z")
        if listed.returncode != 0:
            detail = listed.stderr.strip() or listed.stdout.strip() or "git ls-files failed"
            raise ProjectInstallError(
                compose_refusal(
                    f"install_tracked_paths_unread: {detail}.",
                    recovery=f"Repair Git in {root}, then rerun the same yoke project command.",
                )
            )
        return cls(path for path in listed.stdout.split("\0") if path)

    def covers(self, rel: str) -> bool:
        """True when *rel*, or anything under it, is tracked."""
        rel = rel.replace("\\", "/").strip("/")
        prefix = rel + "/"
        return rel in self.paths or any(path.startswith(prefix) for path in self.paths)

    def split(self, rels: Iterable[str]) -> tuple[list[str], list[str]]:
        """Return ``(writable, tracked)`` in input order."""
        writable: list[str] = []
        tracked: list[str] = []
        for rel in rels:
            (tracked if self.covers(rel) else writable).append(rel)
        return writable, tracked


# The Claude permissions and status-line seed lives in the excluded local file.
CLAUDE_LOCAL_SETTINGS_REL = ".claude/settings.local.json"


def writable_bundle(bundle: dict[str, Any], tracked: TrackedPaths) -> tuple[dict[str, Any], list[str]]:
    """Drop every bundle write whose target Git tracks; name what was kept."""
    from yoke_cli.project_install import managed_markdown, settings_status_line, strategy

    kept: list[str] = []

    def entries(key: str, paths=lambda entry: [entry["path"]]) -> None:
        if key not in bundle:
            return
        selected = []
        for entry in bundle.get(key) or []:
            hits = [rel for rel in paths(entry) if tracked.covers(rel)]
            kept.extend(hits or [])
            if not hits:
                selected.append(entry)
        view[key] = selected

    view = dict(bundle)
    entries("files")
    entries("project_contract_files")
    entries("strategy_files", lambda entry: strategy.strategy_mutation_paths([entry]))
    markdown = bundle.get("managed_markdown")
    if markdown:
        targets = managed_markdown.resolve_targets(markdown)
        blocked = {entry["path"] for entry in targets if tracked.covers(entry["path"])}
        kept.extend(sorted(blocked))
        view["managed_markdown"] = {
            **markdown,
            "targets": [t for t in markdown["targets"] if t.get("path") not in blocked],
        }
    if tracked.covers(CLAUDE_LOCAL_SETTINGS_REL):
        kept.append(CLAUDE_LOCAL_SETTINGS_REL)
        for key in ("claude_settings_permissions", settings_status_line.MANAGED_STATUS_LINE_KEY):
            if view.get(key):
                view[key] = None
    kept.extend(rel for rel in settings_targets() if tracked.covers(rel))
    return view, sorted(set(kept))


def writable_inputs(
    root: Path, bundle: dict[str, Any], manifest: dict[str, Any] | None = None
) -> tuple[TrackedPaths, dict[str, Any], dict[str, Any], list[str]]:
    """Read the tracked paths once and narrow bundle and manifest to the rest.

    ``manifest=None`` reads the checkout's own, after the tracked-manifest
    refusal, so a tracked record is refused rather than parsed.
    """
    from yoke_cli.project_install.files import load_manifest
    from yoke_cli.project_install.hook_platform import native_bundle_hooks

    tracked = TrackedPaths.read(root)
    refuse_tracked_manifest(tracked)
    if manifest is None:
        manifest = load_manifest(root) or {}
    view, preserved = writable_bundle(native_bundle_hooks(bundle), tracked)
    return tracked, view, writable_manifest(manifest, tracked), preserved


def settings_targets() -> list[str]:
    """Every merged settings file a layer may write."""
    from yoke_contracts.cursor_permissions import CURSOR_CONFIG_RELS

    from yoke_cli.project_install.hooks import SETTINGS_FILE_BY_HOOKS_KEY

    return sorted({*SETTINGS_FILE_BY_HOOKS_KEY.values(), *CURSOR_CONFIG_RELS})


def writable_manifest(manifest: dict[str, Any], tracked: TrackedPaths) -> dict[str, Any]:
    """The prior manifest without records for paths Git now tracks.

    A tracked path is the project's, so no layer may prune, rewrite or
    de-merge it from an old record.
    """
    from yoke_contracts.cursor_permissions import CURSOR_PERMISSIONS_MANIFEST_KEY

    from yoke_cli.project_install import settings_status_line

    if not manifest:
        return manifest
    view = dict(manifest)
    for key in ("files", "contract_files", "strategy_files", "managed_markdown", "hook_entries", CURSOR_PERMISSIONS_MANIFEST_KEY):
        section = manifest.get(key)
        if isinstance(section, dict):
            view[key] = {rel: value for rel, value in section.items() if not tracked.covers(rel)}
    for key in ("created_settings_files", "created_strategy_files"):
        created = manifest.get(key)
        if isinstance(created, list):
            view[key] = [rel for rel in created if not tracked.covers(rel)]
    if tracked.covers(CLAUDE_LOCAL_SETTINGS_REL):
        view.pop("settings_permissions", None)
        view.pop(settings_status_line.STATUS_LINE_MANIFEST_KEY, None)
    return view


def exclude_entries(root: Path, manifest: dict[str, Any], tracked: TrackedPaths) -> list[str]:
    """Clone-exclude lines for every untracked file the install created.

    A file the operator already had, such as their own settings file Yoke
    merged hooks into, keeps its ordinary Git visibility. A directory only
    Yoke writes to, with nothing tracked under it, takes one line. In a
    directory people share, such as ``.claude/rules``, each Yoke file takes
    its own line: Git overwrites or discards an excluded file without asking.
    """
    from yoke_contracts.cursor_permissions import CURSOR_PERMISSIONS_MANIFEST_KEY
    from yoke_contracts.project_contract import installed_layer as layer

    from yoke_cli.project_install import clone_excludes
    from yoke_cli.project_install.files import MANIFEST_REL
    from yoke_cli.project_install.install_recovery import PENDING_REL

    paths: list[str] = [MANIFEST_REL, PENDING_REL]
    for key in ("files", "contract_files", "strategy_files", "skill_discovery_links"):
        paths.extend(dict(manifest.get(key) or {}))
    paths.extend(manifest.get("created_settings_files") or [])
    for key in ("managed_markdown", CURSOR_PERMISSIONS_MANIFEST_KEY):
        for rel, record in dict(manifest.get(key) or {}).items():
            if isinstance(record, dict) and (record.get("file_created") or record.get("created_file")):
                paths.append(rel)
    owned_dirs = [
        rel
        for rel in (
            f"{layer.PROJECT_CONTRACT_DEST}/docs",
            layer.CANONICAL_SKILLS_DEST,
            layer.CLAUDE_SKILLS_DEST,
        )
        if not tracked.covers(rel)
    ]
    entries: list[str] = []
    for rel in sorted(set(paths)):
        # The manifest is written right after this, so it never exists yet.
        on_disk = (root / rel).exists() or (root / rel).is_symlink() or rel == MANIFEST_REL
        if tracked.covers(rel) or not on_disk:
            continue
        home = next((d for d in owned_dirs if rel == d or rel.startswith(d + "/")), None)
        # No trailing slash: a discovery entry may be a link, not a directory.
        entry = clone_excludes.entry_for(home or rel)
        if entry not in entries:
            entries.append(entry)
    return entries


def converge_excludes(
    root: Path, manifest: dict[str, Any], tracked: TrackedPaths, owned: list[str]
) -> dict[str, list[str]]:
    """Make the clone excludes match what this install created.

    Base entries stay; owned layer entries the run no longer needs retire.
    """
    from yoke_cli.project_install import clone_excludes

    if not checkout_gate.is_git_checkout(root):
        return {"owned": list(owned)}
    base = [entry for entry in owned if entry in clone_excludes.ENTRIES]
    result = clone_excludes.converge(
        root, [*base, *exclude_entries(root, manifest, tracked)], owned
    )
    return {"layer_added": result["added"], "removed": result["removed"], "owned": result["owned"]}


def tracked_settings(tracked: TrackedPaths) -> frozenset[str]:
    """Merged settings files Git tracks; their layers skip them."""
    return frozenset(rel for rel in settings_targets() if tracked.covers(rel))


def refuse_tracked_manifest(tracked: TrackedPaths) -> None:
    """The ownership record is machine-local; a tracked one cannot be written."""
    from yoke_cli.project_install.files import MANIFEST_REL

    if tracked.covers(MANIFEST_REL):
        raise ProjectInstallError(
            compose_refusal(
                f"install_manifest_tracked: {MANIFEST_REL} is tracked in Git, and install never edits a tracked file.",
                recovery=f"Run `git rm --cached {MANIFEST_REL}` and commit that, then rerun the same yoke project command.",
            )
        )


__all__ = [
    "REPORT_KEY",
    "converge_excludes",
    "refuse_tracked_manifest",
    "tracked_settings",
    "writable_inputs",
    "exclude_entries",
    "TrackedPaths",
    "settings_targets",
    "writable_bundle",
    "writable_manifest",
]
