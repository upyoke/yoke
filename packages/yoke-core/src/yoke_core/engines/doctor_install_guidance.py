"""Install readiness from install-residue and instruction diagnostics."""

from __future__ import annotations

from pathlib import Path

from yoke_contracts.machine_config.schema import mapped_checkouts
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.runtime_ports.instruction_discovery import get_instruction_discovery
from yoke_contracts.runtime_ports.project_install_files import get_project_install_files
from yoke_core.engines.doctor_hc_launcher_authority import (
    _machine_launcher_env,
    hook_config_yoke_problems,
)
from yoke_core.tools.install_yoke_launcher_sweep import (
    canonical_shim_path,
    enumerate_shadow_installs,
)


load_manifest = get_project_install_files().load_manifest


def project_root(args) -> Path:
    from yoke_core.engines.doctor_https_compose import checkout_root_for_project

    root = checkout_root_for_project(str(args.project or ""))
    if root is None:
        raise ValueError(
            "INSTALL_CHECKOUT_MISSING: register the selected project's checkout with `yoke project register`."
        )
    return root


def hc_install_residue(conn, args, rec) -> None:
    try:
        root = project_root(args)
        canonical = canonical_shim_path()
        problems = hook_config_yoke_problems(root, canonical)
        if enumerate_shadow_installs(canonical=canonical, env=_machine_launcher_env()):
            problems.append("another Yoke launcher shadows the canonical install")
        manifest = load_manifest(root)
        if manifest is not None:
            expected = {
                str(project_id)
                for checkout, project_id in mapped_checkouts(
                    machine_config.load_config()
                )
                if Path(checkout).expanduser().resolve() == root.resolve()
            }
            if (
                manifest.get("project_id") is not None
                and str(manifest["project_id"]) not in expected
            ):
                problems.append("install manifest belongs to another project's binding")
        if problems:
            raise ValueError("; ".join(problems))
    except Exception as exc:
        rec.record(
            "install-residue",
            "No configuration from another install",
            "FAIL",
            f"INSTALL_RESIDUE: {exc}. Run `yoke setup` to inspect and repair the existing installation before retrying.",
        )
        return
    rec.record(
        "install-residue",
        "No configuration from another install",
        "PASS",
        "Launcher, hook commands and manifest project binding have no foreign install residue.",
    )


def hc_instruction_discovery(conn, args, rec) -> None:
    try:
        root = project_root(args)
        if (
            not (root / "AGENTS.md").is_file()
            or not (root / ".yoke/docs/agents/harness-discovery.md").is_file()
        ):
            raise ValueError(
                "canonical instructions or their discovery pointer are missing"
            )
        get_instruction_discovery().preflight(root)
    except Exception as exc:
        rec.record(
            "instruction-discovery",
            "Canonical instructions are reachable",
            "FAIL",
            f"INSTRUCTION_DISCOVERY_UNVERIFIED: {exc}. Repair the named instruction setting and run `yoke project install` in that checkout.",
        )
        return
    rec.record(
        "instruction-discovery",
        "Canonical instructions are reachable",
        "PASS",
        "Canonical instruction entry and discovery pointer are reachable; installed harness loading preflight passed.",
    )
