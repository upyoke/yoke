"""Positive ownership of the local-core containers and the host ports they hold.

``yoke core`` removes or replaces a container only when Docker reports it
under one of the launcher's names AND carrying the launcher's label. A
container that reuses a launcher name without the label belongs to someone
else: the launcher refuses it by name instead of deleting it. Host ports
published by owned containers are the launcher's own leftovers, so a
repeat start may reclaim them; any other holder of a port is foreign.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from yoke_cli.local_core import docker_plan as dp
from yoke_cli.local_core.runner import CommandRunner

_INSPECT_FORMAT = (
    '{{index .Config.Labels "' + dp.LABEL_KEY + '"}}|{{json .HostConfig.PortBindings}}'
)


@dataclass(frozen=True)
class Ownership:
    owned: tuple[str, ...] = ()
    ports: frozenset[int] = field(default_factory=frozenset)
    issues: tuple[dp.Issue, ...] = ()


def survey(runner: CommandRunner) -> Ownership:
    """Report which launcher-named containers exist and are positively owned."""
    owned: list[str] = []
    ports: set[int] = set()
    issues: list[dp.Issue] = []
    for name in (dp.API_CONTAINER, dp.DB_CONTAINER):
        result = runner.run(["docker", "inspect", "--format", _INSPECT_FORMAT, name])
        text = (result.stderr or result.stdout).strip()
        if result.returncode != 0:
            if "no such" not in text.lower():
                issues.append(
                    dp.issue(
                        "container_inspect_failed",
                        f"Docker could not inspect container {name}",
                        text[-500:] or "Check the Docker daemon, then retry.",
                    )
                )
            continue
        label, _, bindings = result.stdout.strip().partition("|")
        if label != dp.LABEL_VALUE:
            issues.append(
                dp.issue(
                    "container_not_owned",
                    f"container {name} exists without the {dp.LABEL} label, "
                    "so yoke core does not own it",
                    f"Rename or remove that container yourself (`docker rm -f {name}` "
                    "only if it is disposable), then retry.",
                )
            )
            continue
        owned.append(name)
        ports.update(_host_ports(bindings))
    return Ownership(tuple(owned), frozenset(ports), tuple(issues))


def _host_ports(bindings: str) -> set[int]:
    try:
        parsed = json.loads(bindings or "null")
    except ValueError:
        return set()
    ports: set[int] = set()
    for entries in (parsed or {}).values():
        for entry in entries or ():
            host_port = str((entry or {}).get("HostPort") or "")
            if host_port.isdigit():
                ports.add(int(host_port))
    return ports


__all__ = ["Ownership", "survey"]
