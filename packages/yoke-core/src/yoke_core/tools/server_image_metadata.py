"""Self-identifying release metadata for the Yoke server image."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Iterable, Sequence
from yoke_contracts.stdin_input import StdinUnavailable, read_stdin_text

METADATA_MARKER = "YOKE_SERVER_IMAGE_METADATA="
_METADATA_FIELDS = frozenset({"build", "version"})


class ServerImageMetadataError(ValueError):
    """Raised when image metadata output violates its wire contract."""


@dataclass(frozen=True)
class ServerImageMetadata:
    """Installed product and source identities baked into an image."""

    version: str
    build: str

    def __post_init__(self) -> None:
        values = (self.version, self.build)
        if not all(isinstance(value, str) and value for value in values):
            raise ServerImageMetadataError(
                "metadata build and version must be non-empty strings"
            )


def format_metadata_line(metadata: ServerImageMetadata) -> str:
    """Return one marked, deterministic JSON metadata line."""
    payload = {"build": metadata.build, "version": metadata.version}
    return METADATA_MARKER + json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    )


def parse_metadata_output(output: str) -> ServerImageMetadata:
    """Read exactly one marked envelope while ignoring unrelated output."""
    marked_lines = [
        line for line in output.splitlines() if line.startswith(METADATA_MARKER)
    ]
    if not marked_lines:
        detail = repr(output[:200]) if output else "<empty>"
        raise ServerImageMetadataError(
            f"metadata marker missing; captured output was {detail}"
        )
    if len(marked_lines) != 1:
        raise ServerImageMetadataError(
            f"expected one metadata marker, found {len(marked_lines)}"
        )
    raw_payload = marked_lines[0][len(METADATA_MARKER) :]
    try:
        payload = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        raise ServerImageMetadataError(
            f"metadata envelope is not valid JSON: {exc.msg}"
        ) from exc
    if not isinstance(payload, dict) or set(payload) != _METADATA_FIELDS:
        raise ServerImageMetadataError(
            "metadata envelope must contain exactly build and version"
        )
    return ServerImageMetadata(
        version=payload["version"],
        build=payload["build"],
    )


def installed_metadata() -> ServerImageMetadata:
    """Validate the installed runtime and return its release identities."""
    from yoke_core.tools.product_wheel_validation import verify_installed_boot

    verify_installed_boot()
    return ServerImageMetadata(
        version=version("yoke-core"),
        build=os.environ.get("YOKE_BUILD_SHA", ""),
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("emit", help="Emit installed image metadata.")
    verify = commands.add_parser("verify", help="Verify captured image metadata.")
    verify.add_argument("--expected-version", required=True)
    verify.add_argument("--expected-build", required=True)
    native = commands.add_parser(
        "verify-native", help="Pull, verify, and export a native image digest."
    )
    native.add_argument("--image-ref", required=True)
    native.add_argument("--expected-arch", required=True)
    native.add_argument("--expected-version", required=True)
    native.add_argument("--expected-build", required=True)
    native.add_argument("--digest-dir", type=Path, required=True)
    return parser


def canonicalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def version_mismatches(lock_path: Path, installed: Iterable[tuple[str, str]]) -> list[str]:
    """Report every unlocked or changed distribution, excluding workspace products."""
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    products = {canonicalize_name(name) for name in lock["manifest"]["members"]}
    versions: dict[str, set[str]] = {}
    for package in lock["package"]:
        if "registry" in package["source"]:
            versions.setdefault(canonicalize_name(package["name"]), set()).add(
                package["version"]
            )
    mismatches = []
    for name, actual in sorted(installed):
        name = canonicalize_name(name)
        if name in products:
            continue
        expected = versions.get(name, set())
        if actual not in expected:
            wanted = ",".join(str(value) for value in sorted(expected)) or "absent from uv.lock"
            mismatches.append(f"{name}: installed={actual} locked={wanted}")
    return mismatches


def verify_native_image(args: argparse.Namespace) -> str:
    """Validate the native image before exporting its content-addressed identity."""
    digest = args.image_ref.rsplit("@", 1)[-1]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ServerImageMetadataError(
            f"native build returned malformed digest: {digest}"
        )

    def docker(*command: str) -> str:
        return subprocess.run(
            ["docker", *command],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout

    docker("pull", args.image_ref)
    arch = docker(
        "image", "inspect", "--format", "{{.Architecture}}", args.image_ref
    ).strip()
    if arch != args.expected_arch:
        raise ServerImageMetadataError(
            f"native image architecture mismatch: actual={arch} expected={args.expected_arch}"
        )
    distributions = json.loads(docker(
        "run", "--rm", "--entrypoint", "python3", args.image_ref, "-c",
        "import json; from importlib.metadata import distributions; "
        "print(json.dumps({d.metadata['Name']: d.version for d in distributions()}))",
    ))
    mismatches = version_mismatches(Path("uv.lock"), distributions.items())
    if mismatches:
        raise ServerImageMetadataError(
            "native_image_lock_mismatch:\n" + "\n".join(mismatches)
            + "\nRebuild the native image from uv.lock before publishing."
        )
    output = docker(
        "run",
        "--rm",
        "--entrypoint",
        "python3",
        args.image_ref,
        "-m",
        "yoke_core.tools.server_image_metadata",
        "emit",
    )
    actual = parse_metadata_output(output)
    if actual != ServerImageMetadata(args.expected_version, args.expected_build):
        raise ServerImageMetadataError(
            f"pushed image metadata mismatch: version={actual.version} build={actual.build} "
            f"expected version={args.expected_version} build={args.expected_build}"
        )
    args.digest_dir.mkdir(parents=True, exist_ok=True)
    (args.digest_dir / digest.removeprefix("sha256:")).touch()
    return (
        f"native image verified: arch={arch} "
        f"version={actual.version} build={actual.build} "
        f"locked distributions={json.dumps(distributions, sort_keys=True)}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Emit installed metadata or verify a captured envelope."""
    args = _parser().parse_args(argv)
    if args.command == "verify-native":
        try:
            print(verify_native_image(args))
        except (ServerImageMetadataError, OSError, subprocess.SubprocessError) as exc:
            print(
                f"native server image verification failed: {exc}. "
                "Repair the image build or registry access before retrying.",
                file=sys.stderr,
            )
            return 1
        return 0
    if args.command == "emit":
        try:
            print(format_metadata_line(installed_metadata()))
        except ServerImageMetadataError as exc:
            print(f"server image metadata emission failed: {exc}", file=sys.stderr)
            return 1
        return 0

    try:
        actual = parse_metadata_output(read_stdin_text("the metadata output"))
    except (ServerImageMetadataError, StdinUnavailable) as exc:
        print(f"server image metadata verification failed: {exc}", file=sys.stderr)
        return 1
    if actual.version != args.expected_version or actual.build != args.expected_build:
        print(
            "pushed image metadata mismatch: "
            f"version={actual.version} build={actual.build} "
            f"expected version={args.expected_version} build={args.expected_build}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "METADATA_MARKER",
    "ServerImageMetadata",
    "ServerImageMetadataError",
    "format_metadata_line",
    "installed_metadata",
    "main",
    "parse_metadata_output",
]
