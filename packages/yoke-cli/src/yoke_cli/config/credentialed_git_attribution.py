"""What credential a remote git command actually ran under, recorded not guessed.

A failed remote command is unattributable without this: the same git error
appears whether Yoke supplied a credential the remote rejected or supplied
none at all, and those need opposite responses.

The record is written by the code that builds the environment, at the moment
it decides. An attribution re-derived after the fact answers "what would this
command have done" rather than "what did it do" — it would report a credential
applied whenever the target merely looked like the configured origin, including
on a run that went out with no credential at all.
"""

from __future__ import annotations

from dataclasses import dataclass
import subprocess
from typing import Sequence

from yoke_contracts.github_auth_transience import GITHUB_AUTH_RETRY_RECIPE


# Mirrors yoke_cli.config.repository_sign_in so this module stays import-light.
SIGN_IN_YOKE_APP = "yoke-app"
SIGN_IN_GH = "gh"
SIGN_IN_GLAB = "glab"
SIGN_IN_OWN = "own"

_SOURCES = {
    SIGN_IN_YOKE_APP: "pushed with Yoke GitHub access",
    SIGN_IN_GH: "pushed with your GitHub CLI sign-in",
    SIGN_IN_GLAB: "pushed with your GitLab CLI sign-in",
    SIGN_IN_OWN: "pushed with your own git credentials",
}


@dataclass(frozen=True)
class CredentialDecision:
    """What one git command was given, decided before the command ran."""

    network: bool
    url: str = ""
    web_url: str | None = None
    sign_in: str = ""
    note: str = ""
    # Run as one bounded process group: provider helpers and a GitHub remote's
    # own credentials can start children that must not outlive the deadline.
    bounded: bool = False


LOCAL_COMMAND = CredentialDecision(network=False)


def credential_source(decision: CredentialDecision) -> str:
    """The short label a publication reports for the sign-in it used."""
    return _SOURCES.get(decision.sign_in, "") if decision.network else ""


def attribution(decision: CredentialDecision) -> str:
    """One line naming which credential this command ran under, and why."""

    if not decision.network:
        return ""
    if not decision.url:
        return (
            "No credential was applied: the remote this command would contact "
            "could not be resolved from the checkout, so there was nothing to "
            "authenticate against."
        )
    if decision.sign_in in (SIGN_IN_GH, SIGN_IN_GLAB):
        tool = decision.sign_in
        return (
            f"Git signed in to {decision.url} only through `{tool} auth "
            f"git-credential`, and that sign-in did not work. Run `{tool} auth "
            f"status`, then `{tool} auth login`, and retry."
        )
    if decision.sign_in == SIGN_IN_OWN:
        why = f" ({decision.note})" if decision.note else ""
        return (
            f"Git used your own Git credentials for {decision.url}{why}, and "
            "they did not work. Fix your Git credentials for that remote, sign "
            "in with `gh auth login` or `glab auth login`, or connect the Yoke "
            "GitHub App to this repository with `yoke github connect`, then retry."
        )
    return (
        f"This machine's stored GitHub credential WAS applied, scoped to "
        f"{decision.url}. A credential prompt or authentication failure above "
        "means the remote rejected it rather than that none was supplied. The "
        "usual cause is that another local Yoke operation refreshed the "
        f"authorization while this command was in flight, so {GITHUB_AUTH_RETRY_RECIPE}. "
        "Do not reconnect GitHub to clear it: a reconnect rotates the "
        "authorization and revokes the token every other running command holds."
    )


def attributed(
    result: subprocess.CompletedProcess,
    decision: CredentialDecision,
) -> subprocess.CompletedProcess:
    """Append the credential attribution to a failed command's stderr."""

    line = attribution(decision)
    if not line:
        return result
    stderr = (result.stderr or "").rstrip()
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        result.stdout,
        f"{stderr}\n{line}" if stderr else line,
    )


def command_text(argv: Sequence[str]) -> str:
    """Render a git argument vector for a diagnostic message."""

    return " ".join(str(item) for item in argv)


__all__ = [
    "LOCAL_COMMAND",
    "CredentialDecision",
    "attributed",
    "attribution",
    "command_text",
]


def timeout_result(argv, exc, *, timeout, check, recovery, exit_code):
    """Keep timeout evidence from either policy/credential probes or Git itself."""
    partial = exc.stderr if isinstance(exc.stderr, str) else ""
    detail = (
        f"git {' '.join(argv[1:])} did not finish within {timeout}s. The "
        "command runs non-interactively and cannot be waiting on a "
        "prompt, so the remote is unreachable, slow, or refusing this "
        f"machine's credential. {recovery}"
    )
    detail = f"{partial.rstrip()}\n{detail}" if partial.strip() else detail
    if check:
        raise subprocess.CalledProcessError(
            exit_code, argv, output=exc.output, stderr=detail,
        ) from exc
    output = exc.output if isinstance(exc.output, str) else ""
    return subprocess.CompletedProcess(argv, exit_code, output, detail)
