"""The macOS Test Machine's shell, as the shared SSH baselines drive it."""

from __future__ import annotations

import subprocess

from yoke_contracts.shell_path_state import resolve_path_state_contract
from yoke_harness.ssh_host_baselines import SshHostBaselines

MANAGED_PATH_BLOCK = (
    "# >>> BEGIN YOKE MANAGED PATH >>>\n"
    'export PATH="$HOME/.local/bin:$PATH"\n'
    "# <<< END YOKE MANAGED PATH <<<\n"
)


class FakeMacShell(SshHostBaselines):
    """Record the shell commands a baseline sends; ``path fix`` writes PATH."""

    secret_values: tuple[str, ...] = ()

    @property
    def path_state(self):
        return resolve_path_state_contract(
            target="posix", env={"HOME": self.home, "SHELL": self.shell}
        )

    @property
    def shell_commands(self) -> list[str]:
        return self.__dict__.setdefault("_shell_commands", [])

    def _run(self, command: str, timeout: int = 60):
        self.shell_commands.append(command)
        if command.endswith(" path fix --yes"):
            for name in (".zprofile", ".zshenv"):
                self.files[f"{self.home}/{name}"] = MANAGED_PATH_BLOCK
        return subprocess.CompletedProcess(command, 0, "", "")


__all__ = ["FakeMacShell", "MANAGED_PATH_BLOCK"]
