"""Live relay surface probes and native executable resolution."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time
from typing import Callable, Sequence

from yoke_contracts.harness_cli_manifest import (
    HARNESS_CLI_MANIFESTS, VSCODE_CLI_BY_SURFACE, harness_cli_probe_commands, harness_vscode_surfaces,
)
from yoke_contracts.owner_private_path import keep_owner_private
from yoke_contracts.path_harness_clis import (
    ResolvedNativeCli, resolve_native_cli_source, resolve_vscode_extension_cli,
)
from yoke_contracts.machine_config.relay_instance import strip_relay_owned_python_state
from yoke_harness.linux_desktop_apps import read_linux_desktop_version
from yoke_harness.windows_desktop_apps import read_windows_desktop_version

SURFACE_PROBE_TIMEOUT_SECONDS = 30.0
_VERSION_PATTERN = re.compile(r"\d+(?:\.\d+)+(?:[-+._A-Za-z0-9]*)?")
CLI_SURFACE_PROBES = harness_cli_probe_commands()
APP_SURFACES = ("claude-desktop", "codex-desktop", "cursor-desktop")
MACOS_APP_BUNDLE_PLISTS = {
    "claude-desktop": Path("/Applications/Claude.app/Contents/Info.plist"),
    "codex-desktop": Path("/Applications/ChatGPT.app/Contents/Info.plist"),
    "cursor-desktop": Path("/Applications/Cursor.app/Contents/Info.plist"),
}
EXTENSION_SURFACES = harness_vscode_surfaces()
KNOWN_SURFACE_PROBES = (*CLI_SURFACE_PROBES, *APP_SURFACES, *EXTENSION_SURFACES)


@dataclass(frozen=True)
class SurfaceProbeResult:
    surface: str
    source: str
    verdict: str
    version: str | None
    duration_ms: int
    error: str | None
    observed_at: float

    def to_dict(self) -> dict[str, object]:
        return {
            "surface": self.surface,
            "source": self.source,
            "verdict": self.verdict,
            "version": self.version,
            "duration_ms": self.duration_ms,
            "error": self.error,
            "observed_at": self.observed_at,
        }


def _version_token(text: str) -> str | None:
    matched = _VERSION_PATTERN.search(text)
    return matched.group(0).rstrip("-+._") if matched else None


def resolve_native_cli(command_name: str) -> str | None:
    """Return only the executable for callers that do not report provenance."""
    resolved = resolve_native_cli_source(command_name)
    return resolved.path if resolved else None


def _duration_ms(started_at: float, monotonic: Callable[[], float]) -> int:
    return max(0, round((monotonic() - started_at) * 1000))


def _bounded_error(completed: subprocess.CompletedProcess[str]) -> str:
    text = (completed.stderr or completed.stdout or "").strip().splitlines()
    detail = text[0][:160] if text else "no output"
    return f"exit {completed.returncode}: {detail}"


def probe_cli_surface(
    surface: str,
    command: tuple[str, ...],
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout: float = SURFACE_PROBE_TIMEOUT_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
    clock: Callable[[], float] = time.time,
) -> SurfaceProbeResult:
    started_at = monotonic()
    observed_at = clock()
    executable = resolve_native_cli(command[0])
    if not executable:
        return SurfaceProbeResult(
            surface,
            "exec",
            "missing",
            None,
            _duration_ms(started_at, monotonic),
            f"executable {command[0]!r} was not found",
            observed_at,
        )
    private = next((m.private_config_paths() for m in HARNESS_CLI_MANIFESTS if m.surface_id == surface), ())
    try:
        with keep_owner_private(private):
            completed = runner(
                [executable, *command[1:]], env=strip_relay_owned_python_state(),
                capture_output=True, text=True, timeout=timeout, check=False,
            )
    except subprocess.TimeoutExpired:
        return SurfaceProbeResult(
            surface,
            "exec",
            "timeout",
            None,
            _duration_ms(started_at, monotonic),
            f"timed out after {timeout:g}s",
            observed_at,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return SurfaceProbeResult(
            surface,
            "exec",
            "error",
            None,
            _duration_ms(started_at, monotonic),
            f"{type(exc).__name__}: {exc}",
            observed_at,
        )
    if completed.returncode != 0:
        return SurfaceProbeResult(
            surface,
            "exec",
            "error",
            None,
            _duration_ms(started_at, monotonic),
            _bounded_error(completed),
            observed_at,
        )
    version = _version_token((completed.stdout or completed.stderr or "").strip())
    verdict = "ok" if version else "invalid_output"
    return SurfaceProbeResult(
        surface,
        "exec",
        verdict,
        version,
        _duration_ms(started_at, monotonic),
        None if version else "version output contained no version token",
        observed_at,
    )


def _installed_metadata_result(
    surface: str,
    reader: Callable[[str], tuple[str, str]],
    started_at: float,
    observed_at: float,
    monotonic: Callable[[], float],
) -> SurfaceProbeResult:
    """Map a Linux or Windows installed-metadata read onto a probe verdict."""
    source = "file"
    try:
        source, raw_version = reader(surface)
        version = _version_token(raw_version)
        verdict = "ok" if version else "invalid_output"
        error = None if version else "desktop_version_invalid: reinstall the app"
    except FileNotFoundError as exc:
        verdict, version, error = "missing", None, str(exc)
    except subprocess.TimeoutExpired:
        verdict, version, error = (
            "timeout",
            None,
            "desktop_metadata_timeout: retry the probe after checking package-manager health",
        )
    except (OSError, ValueError, RuntimeError) as exc:
        verdict, version, error = (
            "error",
            None,
            f"desktop_metadata_unreadable: {exc}; check install permissions and retry",
        )
    return SurfaceProbeResult(
        surface,
        source,
        verdict,
        version,
        _duration_ms(started_at, monotonic),
        error,
        observed_at,
    )


def _macos_bundle_result(
    surface: str,
    path: Path,
    started_at: float,
    observed_at: float,
    monotonic: Callable[[], float],
) -> SurfaceProbeResult:
    try:
        with path.open("rb") as handle:
            payload = plistlib.load(handle)
    except FileNotFoundError:
        verdict, version, error = "missing", None, f"{path} was not found"
    except (OSError, ValueError, plistlib.InvalidFileException) as exc:
        verdict, version, error = "error", None, f"{type(exc).__name__}: {exc}"
    else:
        version = _version_token(
            str(payload.get("CFBundleShortVersionString") or "").strip()
        )
        verdict = "ok" if version else "invalid_output"
        error = None if version else "bundle contained no version token"
    return SurfaceProbeResult(
        surface,
        "file",
        verdict,
        version,
        _duration_ms(started_at, monotonic),
        error,
        observed_at,
    )


def probe_app_surface(
    surface: str,
    macos_bundle_plist: Path | None = None,
    *,
    monotonic: Callable[[], float] = time.monotonic,
    clock: Callable[[], float] = time.time,
) -> SurfaceProbeResult:
    """Read one desktop app's installed version for this machine's platform."""
    started_at = monotonic()
    observed_at = clock()
    if sys.platform == "darwin":
        path = macos_bundle_plist or MACOS_APP_BUNDLE_PLISTS[surface]
        return _macos_bundle_result(surface, path, started_at, observed_at, monotonic)
    if sys.platform == "linux":
        reader = read_linux_desktop_version
    elif sys.platform == "win32":
        reader = read_windows_desktop_version
    else:
        return SurfaceProbeResult(
            surface,
            "file",
            "unsupported",
            None,
            _duration_ms(started_at, monotonic),
            f"desktop_platform_unsupported: {sys.platform} has no desktop app probe",
            observed_at,
        )
    return _installed_metadata_result(
        surface, reader, started_at, observed_at, monotonic
    )


def probe_extension_surface(
    surface: str, *, timeout: float = SURFACE_PROBE_TIMEOUT_SECONDS
) -> SurfaceProbeResult:
    manifest = VSCODE_CLI_BY_SURFACE[surface]
    path = resolve_vscode_extension_cli(surface)
    if path:
        return probe_cli_surface(surface, (path, *manifest.version_args), timeout=timeout)
    patterns = " or ".join(manifest.vscode_binaries_for_platform())
    error = f"bundled CLI not found at {patterns}; check the extension install"
    return SurfaceProbeResult(surface, "exec", "missing", None, 0, error, time.time())


def probe_surface(surface: str) -> SurfaceProbeResult:
    if surface in CLI_SURFACE_PROBES:
        return probe_cli_surface(surface, CLI_SURFACE_PROBES[surface])
    if surface in APP_SURFACES:
        return probe_app_surface(surface)
    if surface in EXTENSION_SURFACES:
        return probe_extension_surface(surface)
    return SurfaceProbeResult(
        surface,
        "unknown",
        "unsupported",
        None,
        0,
        f"unknown relay surface {surface!r}",
        time.time(),
    )


def _probe_safely(
    surface: str,
    probe: Callable[[str], SurfaceProbeResult],
) -> SurfaceProbeResult:
    started_at = time.monotonic()
    observed_at = time.time()
    try:
        return probe(surface)
    except Exception as exc:
        source = (
            "exec"
            if surface in CLI_SURFACE_PROBES or surface in EXTENSION_SURFACES
            else "file"
            if surface in APP_SURFACES
            else "unknown"
        )
        return SurfaceProbeResult(
            surface,
            source,
            "error",
            None,
            _duration_ms(started_at, time.monotonic),
            f"{type(exc).__name__}: {exc}",
            observed_at,
        )


def probe_surfaces(
    surfaces: Sequence[str] | None = None,
    *,
    probe: Callable[[str], SurfaceProbeResult] = probe_surface,
) -> tuple[SurfaceProbeResult, ...]:
    selected = tuple(surfaces or KNOWN_SURFACE_PROBES)
    if not selected:
        return ()
    with ThreadPoolExecutor(max_workers=len(selected)) as executor:
        return tuple(
            executor.map(lambda surface: _probe_safely(surface, probe), selected)
        )


__all__ = [
    "APP_SURFACES",
    "CLI_SURFACE_PROBES",
    "EXTENSION_SURFACES",
    "KNOWN_SURFACE_PROBES",
    "MACOS_APP_BUNDLE_PLISTS",
    "SURFACE_PROBE_TIMEOUT_SECONDS",
    "ResolvedNativeCli",
    "SurfaceProbeResult",
    "probe_app_surface",
    "probe_cli_surface",
    "probe_extension_surface",
    "probe_surface",
    "probe_surfaces",
    "resolve_native_cli",
    "resolve_native_cli_source",
]
