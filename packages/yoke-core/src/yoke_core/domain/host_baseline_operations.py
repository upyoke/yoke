"""Route a Machine QA host baseline to the Test Machine's own operations."""

from __future__ import annotations

from dataclasses import dataclass

from yoke_core.domain.host_control_runner import HostControl


_BASELINE_OSES = frozenset({"macos", "linux", "wsl", "windows"})


@dataclass(frozen=True)
class HostBaselineResult:
    name: str
    ok: bool
    evidence: dict[str, object]
    error_code: str | None = None


def run_host_baseline(control: HostControl, name: str) -> HostBaselineResult:
    """Reach one registered baseline through the host's own ``reach_baseline``.

    Every OS installs the release its control plane publishes (the
    distribution of the active connection); none carries its own installer.
    """
    os_name = getattr(control, "os", None)
    if os_name not in _BASELINE_OSES:
        raise ValueError(
            f"host_baseline_os_unsupported: no baseline operation for host OS {os_name!r}; "
            "register the Test Machine with os macos, linux, wsl or windows"
        )
    result = control.reach_baseline(name)
    return HostBaselineResult(name, result.ok, result.evidence, result.error_code)


__all__ = ["HostBaselineResult", "run_host_baseline"]
