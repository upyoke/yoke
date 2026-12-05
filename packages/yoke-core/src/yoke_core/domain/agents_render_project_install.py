"""Project-local Yoke install rendering and drift checks.

The normal substrate renderer owns files inside the Yoke source checkout
(``runtime/harness/...``). External project repos receive an installed
layer instead: ``.claude/``, ``.codex/``, ``.cursor/``, and
``.agents/skills/yoke``.
This module compares and writes that installed shape from the current Yoke
source tree.
"""

from __future__ import annotations

import json
from pathlib import Path

from yoke_contracts.filesystem_safety import (
    atomic_replace_bytes,
    first_symlink_component,
)
from yoke_core.domain.agents_render_claude import render_claude_settings_json
from yoke_core.domain.agents_render_codex import (
    render_codex_agent,
    render_codex_hooks_json,
)
from yoke_core.domain.agents_render_cursor import (
    render_cursor_agent,
    render_cursor_hooks_json,
)
from yoke_core.domain.agents_render_subagent_hooks import (
    CANONICAL_DIR,
    render_claude_agent,
)
from yoke_contracts.project_contract.install_manifest import (
    InstallRecordUnavailable,
    install_manifest_path,
)
from yoke_core.domain.workspace_authority import (
    assert_target_under_session_work_authority,
)


_CLAUDE_SKILL_LINK = Path(".claude") / "skills" / "yoke"
_CODEX_SKILL_LINK = Path(".codex") / "skills" / "yoke"
_CURSOR_SKILL_LINK = Path(".cursor") / "skills" / "yoke"
_SKILL_LINK_TARGET = "../../.agents/skills/yoke"
_SCANNED_CONFIGS = frozenset({
    Path(".claude/settings.json"),
    Path(".cursor/hooks.json"),
})


def is_project_install_root(target_root: Path) -> bool:
    """True when *target_root* looks like a project-local install target."""
    root = Path(target_root)
    if (root / CANONICAL_DIR).exists():
        return False
    return any((root / p).exists() for p in (".claude", ".codex", ".cursor", ".agents"))


def detect_project_install_drift(
    *,
    target_root: Path,
    source_root: Path | None = None,
) -> list[str]:
    """Compare a project-local installed layer against current Yoke source."""
    root = Path(target_root)
    drift: list[str] = []
    copy_skills = _installed_delivery_mode(root) == "copy"
    for rel_path, rendered in _project_install_outputs(
        source_root, copy_skills=copy_skills
    ):
        out_path = root / rel_path
        if rel_path in _SCANNED_CONFIGS:
            symlink = first_symlink_component(
                root, out_path, include_leaf=True,
            )
            if symlink is not None:
                drift.append(
                    f"invalid symlink component: {symlink.relative_to(root)}"
                )
                continue
        if not out_path.exists():
            drift.append(f"missing: {rel_path}")
            continue
        if out_path.read_text(encoding="utf-8") != rendered:
            drift.append(f"drift: {rel_path}")
    if not copy_skills:
        for link_path in (_CLAUDE_SKILL_LINK, _CODEX_SKILL_LINK, _CURSOR_SKILL_LINK):
            from yoke_contracts.project_contract.source_native_views import native_agents_link_drift

            drift.extend(native_agents_link_drift(root, Path(".agents/skills/yoke"), link_path))
    return drift


def write_project_install(
    *,
    target_root: Path,
    dry_run: bool = False,
    source_root: Path | None = None,
) -> dict[str, tuple[str, str]]:
    """Write the project-local installed layer into *target_root*."""
    root = Path(target_root)
    results: dict[str, tuple[str, str]] = {}
    copy_skills = _installed_delivery_mode(root) == "copy"
    outputs = _project_install_outputs(
        source_root, copy_skills=copy_skills
    )
    for rel_path, _rendered in outputs:
        if rel_path not in _SCANNED_CONFIGS:
            continue
        symlink = first_symlink_component(root, root / rel_path)
        if symlink is not None:
            raise RuntimeError(
                f"refusing project-install render through symlinked parent "
                f"{symlink}"
            )
    for rel_path, rendered in outputs:
        out_path = root / rel_path
        materialize = rel_path in _SCANNED_CONFIGS and out_path.is_symlink()
        existing = (
            out_path.read_text(encoding="utf-8")
            if out_path.exists() and not materialize else None
        )
        action = (
            "skip" if existing == rendered and not materialize
            else "would-write" if dry_run else "write"
        )
        if action == "write":
            assert_target_under_session_work_authority(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_replace_bytes(out_path, rendered.encode("utf-8"))
        results[rel_path.as_posix()] = (action, rendered)
    if not copy_skills:
        for link_path in (_CLAUDE_SKILL_LINK, _CODEX_SKILL_LINK, _CURSOR_SKILL_LINK):
            action = _ensure_skill_link(root / link_path, dry_run=dry_run)
            results[link_path.as_posix()] = (action, _SKILL_LINK_TARGET)
    return results


def write_if_applicable(
    *,
    target_root: Path,
    dry_run: bool = False,
) -> dict[str, tuple[str, str]] | None:
    """Return project-install write results when *target_root* is that layout."""
    root = Path(target_root)
    if not is_project_install_root(root):
        return None
    return write_project_install(target_root=root, dry_run=dry_run)


def drift_if_applicable(*, target_root: Path) -> list[str] | None:
    """Return project-install drift when *target_root* is that layout."""
    root = Path(target_root)
    if not is_project_install_root(root):
        return None
    return detect_project_install_drift(target_root=root)


def _project_install_outputs(
    source_root: Path | None,
    *,
    copy_skills: bool = False,
) -> list[tuple[Path, str]]:
    root = Path(source_root) if source_root is not None else _source_root_from_module()
    outputs: list[tuple[Path, str]] = []
    for agent in _agents():
        outputs.append(
            (
                Path(".claude") / "agents" / f"yoke-{agent}.md",
                render_claude_agent(agent, target_root=root),
            )
        )
    outputs.extend(_copied_tree_outputs(
        root / "runtime" / "harness" / "claude" / "agents" / "references",
        Path(".claude") / "agents" / "references",
    ))
    outputs.append((Path(".claude") / "settings.json", render_claude_settings_json()))
    outputs.extend(_copied_tree_outputs(
        root / "runtime" / "harness" / "claude" / "rules",
        Path(".claude") / "rules",
    ))
    for agent in _agents():
        outputs.append(
            (
                Path(".codex") / "agents" / f"yoke-{agent}.toml",
                render_codex_agent(root / CANONICAL_DIR, agent),
            )
        )
    outputs.append((Path(".codex") / "hooks.json", render_codex_hooks_json()))
    for agent in _agents():
        outputs.append(
            (
                Path(".cursor") / "agents" / f"yoke-{agent}.md",
                render_cursor_agent(root / CANONICAL_DIR, agent),
            )
        )
    outputs.append((Path(".cursor") / "hooks.json", render_cursor_hooks_json()))
    skill_source = root / ".agents" / "skills" / "yoke"
    outputs.extend(
        _copied_tree_outputs(skill_source, Path(".agents") / "skills" / "yoke")
    )
    if copy_skills:
        outputs.extend(_copied_tree_outputs(skill_source, _CLAUDE_SKILL_LINK))
        outputs.extend(_copied_tree_outputs(skill_source, _CODEX_SKILL_LINK))
        outputs.extend(_copied_tree_outputs(skill_source, _CURSOR_SKILL_LINK))
    return outputs


def _installed_delivery_mode(target_root: Path) -> str:
    try:
        manifest = install_manifest_path(target_root)
        if not manifest.is_file():
            return "link"
        mode = json.loads(manifest.read_text(encoding="utf-8")).get("mode")
    except (OSError, json.JSONDecodeError, InstallRecordUnavailable):
        return "link"
    return "copy" if mode == "copy" else "link"


def _copied_tree_outputs(source_dir: Path, target_dir: Path) -> list[tuple[Path, str]]:
    outputs: list[tuple[Path, str]] = []
    if not source_dir.is_dir():
        return outputs
    for path in sorted(p for p in source_dir.rglob("*") if p.is_file()):
        outputs.append((
            target_dir / path.relative_to(source_dir),
            path.read_text(encoding="utf-8"),
        ))
    return outputs


def _ensure_skill_link(link_path: Path, *, dry_run: bool) -> str:
    from yoke_contracts.project_contract.source_native_views import ensure_native_agents_link
    from yoke_core.domain.workspace_authority import (
        assert_target_under_session_work_authority,
    )

    root = link_path.parents[2]
    action, _target = ensure_native_agents_link(
        root, Path(".agents/skills/yoke"), link_path.relative_to(root), dry_run=dry_run,
        before_write=assert_target_under_session_work_authority,
    )
    return action


def _source_root_from_module() -> Path:
    path = Path(__file__).resolve()
    for candidate in (path, *path.parents):
        if (candidate / CANONICAL_DIR).is_dir():
            return candidate
    raise RuntimeError("Cannot find Yoke source root for project install render")


def _agents() -> list[str]:
    from yoke_core.domain.agents_render import AGENTS

    return list(AGENTS)


__all__ = [
    "detect_project_install_drift",
    "drift_if_applicable",
    "is_project_install_root",
    "write_if_applicable",
    "write_project_install",
]
