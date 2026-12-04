"""Install-binding vocabulary and Yoke source-checkout detection.

The install binding is a property of a running import: a package
imported from inside a checkout's ``packages/`` source tree is bound to
that checkout; anywhere else (site-packages of a wheel install) it runs
as a packaged wheel. Two status surfaces report it — the CLI-local
``yoke status`` (binding of the running ``yoke_cli`` import) and the
``status.run`` handler twin in yoke-core (binding of the running
``yoke_core`` import) — so the vocabulary and detector live here, where
both packages can import them, and the two reports keep one JSON shape.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Union


# Every hook process reads its own wheel's binding. ``importlib.metadata``
# and the ``email`` parser it loads cost more than the read itself, so the
# installed ``.dist-info`` folder is read directly, in the same ``sys.path``
# order ``importlib.metadata.distribution`` searches.
_DIST_INFO_SUFFIX = ".dist-info"
_NAME_SEPARATORS = re.compile(r"[-_.]+")


def _normalized_name(name: str) -> str:
    return _NAME_SEPARATORS.sub("_", name).casefold()


class InstalledDistribution:
    """One installed ``.dist-info`` folder and the directory that holds it."""

    def __init__(self, dist_info: Path) -> None:
        self._dist_info = dist_info

    @property
    def version(self) -> str:
        for line in (self.read_metadata("METADATA") or "").splitlines():
            if not line:
                break  # Headers end at the first blank line.
            key, _, value = line.partition(":")
            if key.strip().casefold() == "version":
                return value.strip()
        return ""

    def locate_file(self, path: Union[str, Path]) -> Path:
        return self._dist_info.parent / path

    def read_metadata(self, filename: str) -> Optional[str]:
        try:
            return (self._dist_info / filename).read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return None


def _distribution(name: str) -> InstalledDistribution:
    """The first ``sys.path`` entry's installed distribution named ``name``."""
    wanted = _normalized_name(name)
    for entry in sys.path:
        try:
            names = os.listdir(entry or ".")
        except OSError:
            continue  # Zip archives and missing entries hold no dist-info.
        for candidate in sorted(names):
            if not candidate.endswith(_DIST_INFO_SUFFIX):
                continue
            stem = candidate[: -len(_DIST_INFO_SUFFIX)].split("-", 1)[0]
            if _normalized_name(stem) == wanted:
                return InstalledDistribution(Path(entry or ".") / candidate)
    raise ModuleNotFoundError(f"no installed distribution named {name}")

#: The client CLI distribution; released in lockstep with the engine from
#: one repository version, so it is a valid skew-comparison base on
#: installs that carry no engine. It lives here so every hook process can
#: read its own binding without the version-comparison imports.
CLIENT_DISTRIBUTION_NAME = "yoke-cli"

KIND_PACKAGED_WHEEL = "packaged_wheel"
KIND_SOURCE_CHECKOUT = "source_checkout"

# Directory that holds the per-package source roots inside a Yoke checkout
# (``<root>/packages/<dist>/src/<package>/...``).
CHECKOUT_PACKAGES_DIR_NAME = "packages"

# Set by ``yoke dev run`` on its child to the claimed source checkout it bound,
# so a nested command can tell a lane-source run from the operator's launcher.
SOURCE_DEV_RUN_ROOT_ENV = "YOKE_SOURCE_DEV_RUN_ROOT"

# setuptools-scm writes the build's version control facts into each wheel.
SCM_VERSION_FILENAME = "scm_version.json"
_FULL_COMMIT = re.compile(r"^[0-9a-f]{40}$")


def is_yoke_source_checkout(root: Path) -> bool:
    """True iff *root* looks like the Yoke source checkout."""
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        text = pyproject.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return 'name = "yoke"' in text and (root / "runtime" / "harness").is_dir()


def source_checkout_root(module_file: Union[str, Path]) -> Optional[Path]:
    """The Yoke source checkout *module_file* physically lives in, or ``None``.

    A wheel install resolves from site-packages, which never sits inside a
    checkout's ``packages/`` tree — even when the venv itself lives inside a
    checkout — so requiring a ``packages`` ancestor whose parent is a real
    Yoke checkout separates the two shapes without false positives.
    """
    for parent in Path(module_file).parents:
        if parent.name != CHECKOUT_PACKAGES_DIR_NAME:
            continue
        root = parent.parent
        if is_yoke_source_checkout(root):
            return root
    return None


def distribution_version_for_module(
    distribution_name: str,
    module_file: Union[str, Path, None],
    *,
    source_value: str = "",
) -> str:
    """Return metadata version only when it owns ``module_file``.

    Distribution metadata is process-global, while imports can be rebound by
    ``PYTHONPATH`` or an editable checkout.  Looking up a distribution name
    alone can therefore report an unrelated wheel's version for source code
    loaded from elsewhere. Source checkouts return ``source_value``; packaged
    modules return a version only when their origin is under the matching
    distribution's installed root.
    """

    module_path = _module_path(module_file)
    if module_path is None:
        return ""
    if source_checkout_root(module_path):
        return source_value
    installed = _owning_distribution(distribution_name, module_path)
    return str(installed.version or "") if installed is not None else ""


def distribution_source_commit_for_module(
    distribution_name: str, module_file: Union[str, Path, None]
) -> str:
    """Full source commit the owning wheel was built from, or ``""``.

    setuptools-scm records the build commit as ``node`` (``g<40 hex>``) in the
    wheel's ``scm_version.json``. Like the version, it is read only from the
    distribution that owns ``module_file``; source checkouts have none.
    """

    module_path = _module_path(module_file)
    if module_path is None or source_checkout_root(module_path):
        return ""
    installed = _owning_distribution(distribution_name, module_path)
    if installed is None:
        return ""
    try:
        recorded = json.loads(installed.read_metadata(SCM_VERSION_FILENAME) or "{}")
    except (OSError, ValueError):
        return ""
    node = str(recorded.get("node") or "") if isinstance(recorded, dict) else ""
    commit = node[1:] if node.startswith("g") else node
    return commit if _FULL_COMMIT.fullmatch(commit) else ""


def _module_path(module_file: Union[str, Path, None]) -> Optional[Path]:
    if not module_file:
        return None
    try:
        return Path(module_file).resolve()
    except (OSError, TypeError, ValueError):
        return None


def _recorded_paths(installed: InstalledDistribution) -> list[str]:
    """RECORD's path column, read without statting each recorded file.

    A wheel records about a thousand files; statting each one (as
    ``importlib.metadata``'s ``Distribution.files`` does) cost hundreds of
    milliseconds per hook on Windows.
    """
    import csv

    text = installed.read_metadata("RECORD") or ""
    return [row[0] for row in csv.reader(text.splitlines()) if row]


def _owning_distribution(
    distribution_name: str, module_path: Path
) -> Optional[InstalledDistribution]:
    """The installed distribution whose recorded files include ``module_path``."""

    try:
        installed = _distribution(distribution_name)
        distribution_root = Path(installed.locate_file("")).resolve()
    except (ModuleNotFoundError, OSError, TypeError, ValueError):
        return None
    if not module_path.is_relative_to(distribution_root):
        return None
    try:
        relative = module_path.relative_to(distribution_root)
        name = relative.name.casefold()
        # Resolve only the matching entry to retain the physical ownership
        # check without touching every other module on each hook.
        owns_module = any(
            entry.replace("\\", "/").rsplit("/", 1)[-1].casefold() == name
            and Path(entry) == relative
            and Path(installed.locate_file(entry)).resolve() == module_path
            for entry in _recorded_paths(installed)
        )
    except (OSError, TypeError, ValueError):
        return None
    return installed if owns_module else None


def label(binding: Mapping[str, Any]) -> str:
    """One-line factual label for an install-binding mapping."""

    if binding.get("kind") == KIND_SOURCE_CHECKOUT:
        return f"source checkout {binding.get('checkout_root')}"
    return f"packaged wheel {binding.get('version') or '<unknown version>'}"


__all__ = [
    "CHECKOUT_PACKAGES_DIR_NAME",
    "CLIENT_DISTRIBUTION_NAME",
    "InstalledDistribution",
    "KIND_PACKAGED_WHEEL",
    "KIND_SOURCE_CHECKOUT",
    "SCM_VERSION_FILENAME",
    "SOURCE_DEV_RUN_ROOT_ENV",
    "distribution_source_commit_for_module",
    "distribution_version_for_module",
    "is_yoke_source_checkout",
    "label",
    "source_checkout_root",
]
