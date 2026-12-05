"""Azure service-principal login with a disposable, private Azure CLI cache."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from yoke_contracts.azure_cli_prerequisite import check_azure_cli
from yoke_contracts.designed_wait import announce_designed_wait
from yoke_contracts.machine_config.capability_secret_store import (
    read_machine_capability_secret,
    MachineCapabilitySecretError,
)

from yoke_contracts.machine_config.capability_secrets import AZURE_ADMIN_CAPABILITY

CAPABILITY = AZURE_ADMIN_CAPABILITY
SETTING_KEYS = ("tenant_id", "client_id", "subscription_id")
SECRET_KEY = "client_secret"

# One Azure control-plane read has been seen to take 80 s while sign-in answered
# in well under a second; each retried read gets more than that per attempt.
POWER_READ_TIMEOUT_SECONDS = 150
POWER_READ_ATTEMPTS = 3
POWER_READ_BACKOFF_SECONDS = 10


class AzureAdminError(RuntimeError):
    """An Azure command failed without exposing its credential-bearing arguments."""


class AzureAdminTimeout(AzureAdminError):
    """An Azure command ran out of time; a mutating call may still have landed."""


@dataclass(frozen=True)
class ReadRetry:
    """Opt-in retry of an idempotent Azure read that times out.

    Only the Test Machine power path passes one, for its sign-in and its VM and
    NIC reads; every other caller keeps one attempt with its own timeout.
    """

    emit: Callable[[str], None]
    sleeper: Callable[[float], None] = time.sleep
    attempts: int = POWER_READ_ATTEMPTS
    timeout: int = POWER_READ_TIMEOUT_SECONDS
    backoff: float = POWER_READ_BACKOFF_SECONDS

    def announce(self, action: str, failed: int) -> None:
        left = self.attempts - failed
        announce_designed_wait(
            f"Azure {action} timed out after {self.timeout}s; retrying "
            f"(attempt {failed + 1} of {self.attempts})",
            max_wait_seconds=left * self.timeout + self.backoff,
            write=self.emit,
        )


def _run(argv: list[str], *, env: dict[str, str], timeout: int):
    return subprocess.run(
        argv, env=env, capture_output=True, text=True, timeout=timeout, check=False
    )


def run_checked(
    run: Callable[..., Any],
    argv: list[str],
    env: dict[str, str],
    *,
    action: str,
    timeout: int = 60,
    secret: str = "",
    retry: ReadRetry | None = None,
) -> Any:
    attempts = retry.attempts if retry else 1
    timeout = retry.timeout if retry else timeout
    for attempt in range(1, attempts + 1):
        try:
            result = run(argv, env=env, timeout=timeout)
            break
        except OSError as exc:
            raise AzureAdminError(
                f"Azure {action} could not finish ({type(exc).__name__}); "
                "check network access and `az --version`, then retry"
            ) from None
        except subprocess.TimeoutExpired:
            # TimeoutExpired carries the login argv, including the client secret.
            if attempt == attempts:
                tried = f" in {attempts} attempts" if attempts > 1 else ""
                raise AzureAdminTimeout(
                    f"Azure {action} could not finish (TimeoutExpired after "
                    f"{timeout}s{tried}); check network access and `az --version`, "
                    "then retry"
                ) from None
            assert retry is not None
            retry.announce(action, attempt)
            retry.sleeper(retry.backoff)
    if result.returncode:
        detail = (result.stderr or result.stdout or "no diagnostic").strip()
        if secret:
            detail = detail.replace(secret, "[redacted]")
        raise AzureAdminError(
            f"Azure {action} failed: {detail[:500]}; "
            "check the service principal permissions and retry"
        )
    return result


@contextmanager
def azure_session(
    project: str,
    settings: Mapping[str, Any],
    *,
    run: Callable[..., Any] = _run,
    retry: ReadRetry | None = None,
) -> Iterator[tuple[tuple[str, ...], dict[str, str]]]:
    missing = [key for key in SETTING_KEYS if not str(settings.get(key) or "").strip()]
    try:
        secret = read_machine_capability_secret(project, CAPABILITY, SECRET_KEY)
    except MachineCapabilitySecretError as exc:
        raise AzureAdminError(
            f"{exc}; restore the local client_secret with "
            f"`yoke azure admin-link --project {project}` and retry"
        ) from exc
    if missing or not secret:
        raise AzureAdminError(
            f"azure-admin is incomplete (missing {', '.join(missing + ([] if secret else [SECRET_KEY]))}); "
            f"run `yoke azure admin-link --project {project}` and follow its setup commands"
        )
    cli = check_azure_cli()
    with tempfile.TemporaryDirectory(prefix="yoke-azure-") as cache:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("AZURE_", "ARM_"))
        }
        env.update(
            AZURE_CONFIG_DIR=cache,
            AZURE_CORE_COLLECT_TELEMETRY="false",
            AZURE_EXTENSION_USE_DYNAMIC_INSTALL="no",
        )
        run_checked(
            run,
            [
                *cli.command,
                "login",
                "--service-principal",
                "--username",
                str(settings["client_id"]),
                f"--password={secret}",
                "--tenant",
                str(settings["tenant_id"]),
                "--output",
                "none",
            ],
            env,
            action="service-principal login",
            secret=secret,
            retry=retry,
        )
        run_checked(
            run,
            [
                *cli.command,
                "account",
                "set",
                "--subscription",
                str(settings["subscription_id"]),
            ],
            env,
            action="subscription selection",
            secret=secret,
            retry=retry,
        )
        yield cli.command, env
