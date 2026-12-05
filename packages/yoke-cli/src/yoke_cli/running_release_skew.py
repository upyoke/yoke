"""Relate the running CLI or source checkout to a reference engine release."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from yoke_contracts.engine_version import (
    UNRESOLVED_SCM_FALLBACK_VERSION,
    compare_engine_versions,
)
from yoke_contracts.install_binding import source_checkout_root
from yoke_cli.transport import source_build_skew


RUNNING_AHEAD = "running_ahead"
RUNNING_BEHIND = "running_behind"
RUNNING_EQUAL = "running_equal"
RUNNING_DIVERGED = "running_diverged"
RUNNING_UNKNOWN = "running_unknown"


@dataclass(frozen=True)
class RunningReleaseComparison:
    """Relationship of the running code to one reference engine release."""

    relationship: str
    reference_release: str
    running_version: str = ""
    source_checkout: str = ""
    detail: str = ""


def _source_comparison(
    checkout: Path,
    reference_release: str,
    reference_build: str,
) -> RunningReleaseComparison:
    source = source_build_skew.compare_to_server_build(
        str(checkout),
        reference_build,
    )
    relationship = {
        source_build_skew.AHEAD: RUNNING_AHEAD,
        source_build_skew.BEHIND: RUNNING_BEHIND,
        source_build_skew.EQUAL: RUNNING_EQUAL,
        source_build_skew.DIVERGED: RUNNING_DIVERGED,
    }.get(source.relationship, RUNNING_UNKNOWN)
    return RunningReleaseComparison(
        relationship,
        reference_release,
        source_checkout=str(checkout),
        detail=source.reason,
    )


def compare_running_to_release(
    reference_release: str,
    *,
    running_version: str,
    running_module_file: str,
) -> RunningReleaseComparison:
    """Relate packaged or source-bound running code to *reference_release*."""
    reference = str(reference_release or "").strip()
    current = str(running_version or "").strip()
    if not reference:
        return RunningReleaseComparison(
            RUNNING_UNKNOWN,
            reference,
            running_version=current,
            detail="reference engine release is unavailable",
        )
    checkout = source_checkout_root(running_module_file)
    if (
        reference == UNRESOLVED_SCM_FALLBACK_VERSION
        or current == UNRESOLVED_SCM_FALLBACK_VERSION
    ):
        return RunningReleaseComparison(
            RUNNING_UNKNOWN,
            reference,
            running_version=current,
            detail="reference engine release is an unresolved source fallback",
        )
    if current:
        ordering = compare_engine_versions(current, reference)
        relationship = {
            -1: RUNNING_BEHIND,
            0: RUNNING_EQUAL,
            1: RUNNING_AHEAD,
        }.get(ordering, RUNNING_UNKNOWN)
        return RunningReleaseComparison(
            relationship,
            reference,
            running_version=current,
            detail=("engine versions are not comparable" if ordering is None else ""),
        )

    if checkout is None:
        return RunningReleaseComparison(
            RUNNING_UNKNOWN,
            reference,
            detail="running code has no package version or source checkout",
        )
    return _source_comparison(checkout, reference, reference)


def running_identity() -> tuple[str, str]:
    """This CLI's release version and module origin, the comparison inputs."""
    import yoke_cli
    from yoke_cli.config import install_binding

    return (
        install_binding.distribution_version(),
        str(yoke_cli.__file__ or ""),
    )


__all__ = [
    "RUNNING_AHEAD",
    "RUNNING_BEHIND",
    "RUNNING_DIVERGED",
    "RUNNING_EQUAL",
    "RUNNING_UNKNOWN",
    "RunningReleaseComparison",
    "compare_running_to_release",
    "running_identity",
]
