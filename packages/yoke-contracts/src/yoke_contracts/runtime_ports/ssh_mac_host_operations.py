"""Runtime interface for ssh mac host operations."""

from __future__ import annotations

from typing import Any, Protocol, cast

from yoke_contracts.runtime_ports.loader import load_port


class SshMacHostOperations(Protocol):
    """Operations and values supplied by the executing adapter."""

    SshMacHostOperations: type[Any]


def get_ssh_mac_host_operations() -> SshMacHostOperations:
    return cast(SshMacHostOperations, load_port("ssh_mac_host_operations", SshMacHostOperations))
