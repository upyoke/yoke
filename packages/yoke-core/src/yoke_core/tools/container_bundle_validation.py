"""Check the image serves its packaged tree and renders a project bundle."""

from __future__ import annotations

import argparse

from yoke_core.domain.install_bundle_sources import HARNESS_MANIFEST_SOURCES

# Packaged-tree files the machine skill and agent install and the docs
# readers need; a tree without them is incomplete.
REQUIRED_TREE_FILES = (
    "docs/public/index.md",
    "docs/public/agents/rules.md",
    ".agents/skills/yoke/SKILL.md",
    *HARNESS_MANIFEST_SOURCES,
)


class ContainerBundleError(AssertionError):
    """The image's packaged tree or rendered bundle is incomplete."""


def verify_project_bundle() -> dict:
    """Render from the real server tree, replacing only project database state.

    The server tree must be the installed wheel's packaged tree, and it must
    carry every file in :data:`REQUIRED_TREE_FILES`.
    """
    from unittest.mock import Mock, patch

    from yoke_core.domain import install_bundle, install_bundle_project
    from yoke_core.domain import project_policy_capabilities

    root = install_bundle.server_tree_root()
    if root.resolve() != install_bundle.packaged_tree_root().resolve():
        raise ContainerBundleError(
            f"IMAGE_SERVER_TREE_NOT_PACKAGED: the image serves {root}, not the "
            "installed wheel's packaged tree. Remove YOKE_SERVER_TREE_ROOT from "
            "the image environment and rebuild."
        )
    missing = [rel for rel in REQUIRED_TREE_FILES if not (root / rel).is_file()]
    if missing:
        raise ContainerBundleError(
            f"IMAGE_TREE_INCOMPLETE: the packaged tree at {root} lacks "
            f"{', '.join(missing)}. Rebuild the yoke-core wheel from a full "
            "source checkout."
        )
    # Image construction has no tenant database. Keep every filesystem reader
    # and renderer real while supplying the project-owned database boundaries.
    with (
        patch.object(
            install_bundle_project,
            "_project_row",
            return_value=("image-check", "Image check", "main"),
        ),
        patch.object(install_bundle_project, "_strategy_files", return_value=[]),
        patch.object(
            project_policy_capabilities,
            "ensure_default_policy_capabilities",
            return_value={},
        ),
    ):
        return install_bundle_project.build_project_bundle(1, Mock())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify")
    parser.parse_args(argv)
    bundle = verify_project_bundle()
    print(
        "container project bundle passed: "
        f"{len(bundle['project_contract_files'])} contract files"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
