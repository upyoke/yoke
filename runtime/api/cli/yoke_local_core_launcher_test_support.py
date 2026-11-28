"""A Docker stand-in for local-core launcher tests.

It keeps the containers ``docker run -d`` creates (name, label, published
host ports) so ownership inspection, removal, readiness probes and status
answer the way the real daemon does for the same command sequence.
"""

from __future__ import annotations

import json
from typing import Mapping, Sequence

from yoke_cli.local_core.runner import CommandResult

TOKEN = "yoke-test-token"
LAUNCHER_LABEL = "com.yoke.local-core=1"


class FakeRunner:
    def __init__(
        self,
        *,
        docker_rc: int = 0,
        not_ready_probes: int = 0,
        bootstrap_rcs: Sequence[int] = (),
        api_states: Sequence[str] = (),
    ) -> None:
        self.docker_rc = docker_rc
        self.not_ready_probes = not_ready_probes
        self.bootstrap_rcs = list(bootstrap_rcs)
        self.api_states = list(api_states)
        self.calls: list[tuple[str, ...]] = []
        self.containers: dict[str, dict[str, object]] = {}
        self.volumes: set[str] = set()

    def add_container(
        self, name: str, *, labeled: bool = True, ports: Sequence[int] = ()
    ) -> None:
        self.containers[name] = {"labeled": labeled, "ports": list(ports)}

    def run(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        timeout: int = 30,
    ) -> CommandResult:
        cmd = tuple(str(part) for part in args)
        self.calls.append(cmd)
        if cmd[:3] == ("docker", "version", "--format"):
            if self.docker_rc == 127:
                return CommandResult(cmd, 127, "", "docker missing")
            return CommandResult(cmd, self.docker_rc, "26.0.0\n", "")
        if self.docker_rc != 0:
            return CommandResult(cmd, self.docker_rc, "", "docker missing")
        if cmd[:2] == ("docker", "inspect"):
            return self._inspect(cmd)
        if cmd[:3] == ("docker", "rm", "-f"):
            for name in cmd[3:]:
                self.containers.pop(name, None)
            return CommandResult(cmd, 0, "\n".join(cmd[3:]), "")
        if cmd[:3] == ("docker", "volume", "create"):
            self.volumes.add(cmd[3])
            return CommandResult(cmd, 0, cmd[3], "")
        if cmd[:3] == ("docker", "run", "-d"):
            return self._run_detached(cmd)
        if "pg_isready" in cmd:
            if self.not_ready_probes > 0:
                self.not_ready_probes -= 1
                return CommandResult(cmd, 2, "127.0.0.1:5432 - no response\n", "")
            return CommandResult(cmd, 0, "127.0.0.1:5432 - accepting connections\n")
        if "yoke_core.domain.environment_bootstrap" in cmd:
            rc = self.bootstrap_rcs.pop(0) if self.bootstrap_rcs else 0
            return CommandResult(cmd, rc, "", "connection refused" if rc else "")
        if "yoke_core.domain.api_tokens_cli" in cmd:
            return CommandResult(cmd, 0, json.dumps({"raw_token": TOKEN}), "")
        return CommandResult(cmd, 0, "", "")

    def _inspect(self, cmd: tuple[str, ...]) -> CommandResult:
        name = cmd[-1]
        container = self.containers.get(name)
        if container is None:
            return CommandResult(cmd, 1, "", f"error: no such object: {name}")
        if "Config.Labels" in cmd[3]:
            label = "1" if container["labeled"] else "<no value>"
            bindings = {
                "5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]
                for port in container["ports"]  # type: ignore[union-attr]
            }
            return CommandResult(cmd, 0, f"{label}|{json.dumps(bindings)}\n", "")
        if name == "yoke-local-core-api" and self.api_states:
            return CommandResult(cmd, 0, self.api_states.pop(0) + "\n", "")
        return CommandResult(cmd, 0, "true healthy\n", "")

    def _run_detached(self, cmd: tuple[str, ...]) -> CommandResult:
        name = cmd[cmd.index("--name") + 1]
        if name in self.containers:
            return CommandResult(
                cmd,
                125,
                "",
                f'Conflict. The container name "/{name}" is already in use',
            )
        ports = [
            int(cmd[i + 1].split(":")[1]) for i, arg in enumerate(cmd) if arg == "-p"
        ]
        labeled = "--label" in cmd and cmd[cmd.index("--label") + 1] == LAUNCHER_LABEL
        self.add_container(name, labeled=labeled, ports=ports)
        return CommandResult(cmd, 0, f"{name}-id\n", "")
