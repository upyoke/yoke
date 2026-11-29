"""Authorize Git with isolated App access or bounded user credentials."""

from __future__ import annotations

import subprocess
from contextlib import contextmanager
from typing import Any, Iterator, Mapping, Sequence

from yoke_cli.config import credentialed_git_attribution as attribution
from yoke_cli.config.credentialed_git_command import (
    contact_url,
    is_network_command,
    split_git_args, command_cwd,
)
from yoke_contracts.github_auth_transience import GITHUB_AUTH_RETRY_RECIPE
from yoke_contracts import terminal_detached_process
from yoke_cli.config.review_hosts import review_access, review_host, review_sign_in  # noqa: F401

# Return refusals in Git's existing failed-command shape.
REFUSAL_EXIT_CODE = 128
TIMEOUT_EXIT_CODE = 124

RECONNECT_RECOVERY = (
    "Yoke reaches GitHub with this machine's GitHub App user authorization "
    "and nothing else stands in for it. Run `yoke github status` to see what "
    "is stored, then `yoke github connect` to authorize this machine."
)
# Reconnect only for permanent failure: it revokes other in-flight tokens.
TRANSIENT_RECOVERY = (
    "The stored authorization still stands: this read collided with another "
    "local GitHub operation or could not reach GitHub, so "
    f"{GITHUB_AUTH_RETRY_RECIPE}. Do not reconnect GitHub to clear it — a "
    "reconnect rotates the authorization and revokes the token every other "
    "running command is carrying."
)


class CredentialedGitError(RuntimeError):
    """A remote git command has no credential for the origin it must contact."""


def run(
    args: Sequence[str],
    *,
    cwd: str | None = None,
    capture: bool = True,
    check: bool = False,
    timeout: int | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run Git with its selected credential; failures name their recovery."""
    argv = ["git", *(str(item) for item in args)]
    try:
        with _decided_environment(args, cwd=cwd, base=env) as (
            resolved_env,
            decision,
        ):
            if decision.bounded:
                result = _run_own_credentials(argv, cwd, resolved_env, timeout)
            else:
                result = _run(
                    argv,
                    cwd=cwd,
                    capture=capture,
                    check=check,
                    timeout=timeout,
                    env=resolved_env,
                )
        if result.returncode != 0:
            result = attribution.attributed(result, decision)
        result.credential_source = attribution.credential_source(decision)
        if check and result.returncode:
            raise subprocess.CalledProcessError(
                result.returncode, argv, output=result.stdout, stderr=result.stderr
            )
        return result
    except subprocess.TimeoutExpired as exc:
        return attribution.timeout_result(
            argv, exc, timeout=timeout, check=check,
            recovery=TRANSIENT_RECOVERY, exit_code=TIMEOUT_EXIT_CODE,
        )
    except CredentialedGitError as exc:
        if check:
            raise subprocess.CalledProcessError(
                REFUSAL_EXIT_CODE,
                argv,
                output="",
                stderr=str(exc),
            ) from exc
        return subprocess.CompletedProcess(argv, REFUSAL_EXIT_CODE, "", str(exc))


@contextmanager
def git_environment(
    args: Sequence[str],
    *,
    cwd: str | None = None,
    base: Mapping[str, str] | None = None,
) -> Iterator[dict[str, str]]:
    """Yield the environment ``args`` must run under."""

    with _decided_environment(args, cwd=cwd, base=base) as (env, _decision):
        yield env


@contextmanager
def _decided_environment(
    args: Sequence[str],
    *,
    cwd: str | None,
    base: Mapping[str, str] | None,
) -> Iterator[tuple[dict[str, str], attribution.CredentialDecision]]:
    """Carry the one sign-in :mod:`.repository_sign_in` picks with its environment."""
    from yoke_cli.config import repository_sign_in as sign_in
    from yoke_cli.config.project_git_environment import (
        git_config_env,
        non_interactive_git_env,
    )

    if not is_network_command(args):
        yield non_interactive_git_env(base), attribution.LOCAL_COMMAND
        return
    from yoke_cli.config import project_publication_destination as destination

    if split_git_args(args)[1] == "push" and destination.read_only(command_cwd(args, cwd) or "."):
        raise CredentialedGitError(destination.recovery())
    url = contact_url(args, cwd)
    web_url = configured_web_url()
    if not url:
        yield non_interactive_git_env(base), attribution.CredentialDecision(network=True)
        return
    is_github = is_configured_github(url, web_url)
    try:
        selected = sign_in.select(
            url,
            is_github=is_github,
            app_token=(lambda: stored_app_token(url, web_url)) if is_github else None,
            api_url=sign_in.configured_api_url(),
        )
    except sign_in.SignInUnreadable as exc:
        raise CredentialedGitError(f"{exc}. {TRANSIENT_RECOVERY}") from exc
    decision = attribution.CredentialDecision(
        network=True, url=url, web_url=web_url, sign_in=selected.kind, note=selected.note,
        bounded=selected.kind != sign_in.SIGN_IN_YOKE_APP
        and (is_github or selected.kind != sign_in.SIGN_IN_OWN),
    )
    if selected.kind == sign_in.SIGN_IN_YOKE_APP:
        with credentialed_github_env(
            url, web_url=web_url, base=base, token=selected.token
        ) as env:
            yield env, decision
        return
    entries = ("credential.interactive=false", "core.askPass=", *selected.helper_entries())
    yield (
        git_config_env(entries, base=base) if decision.bounded else non_interactive_git_env(base)
    ), decision


def stored_app_token(url: str, web_url: str | None) -> str:
    """The stored App user token; empty when this machine holds no authorization."""
    from yoke_cli.config.project_git_remote_url import clean_remote_url
    from yoke_contracts.machine_config import reader as machine_config

    try:
        return resolve_token(clean_remote_url(url, web_url=web_url))
    except CredentialedGitError:
        try:
            github = machine_config.github_config(None)
        except machine_config.MachineConfigError as exc:
            raise CredentialedGitError(str(exc)) from exc
        if (github or {}).get("authorization") is not None:
            raise
        return ""


@contextmanager
def credentialed_github_env(
    url: str,
    *,
    web_url: str | None,
    base: Mapping[str, str] | None = None,
    token: str = "",
) -> Iterator[dict[str, str]]:
    """Yield the isolated stored-token environment or refuse with recovery."""
    from yoke_cli.config.project_git_environment import isolated_network_git_env
    from yoke_cli.config.project_git_remote_url import clean_remote_url
    from yoke_cli.config.project_git_transport import isolated_remote_config

    https_url = clean_remote_url(url, web_url=web_url)
    token = token or resolve_token(https_url)
    entries = (
        *isolated_remote_config(https_url, token=token, web_url=web_url),
        *_ssh_rewrite_entries(web_url),
    )
    with isolated_network_git_env(
        entries,
        base=base,
        allow_protocols="https",
    ) as env:
        yield env


def branch_policy(repo_root: str, target: str) -> dict[str, str]:
    """Whether ``origin``'s ``target`` takes a direct push, read with its sign-in."""
    from yoke_cli.config.repository_branch_policy import read

    return read(repo_root, target)


def resolve_token(https_url: str) -> str:
    """Read the shared cached token, retrying transient failures."""
    from yoke_cli.config import github_git_credential_store as store
    from yoke_cli.config import github_local_user_access
    from yoke_cli.config import github_merge_path_binding
    from yoke_contracts.machine_config import reader as machine_config
    from yoke_contracts.github_auth_transience import call_with_transient_retry

    # Prove the profile through the HTTPS sibling, even under an admin connection.
    selection = github_merge_path_binding.resolve_selection()
    try:
        credential = call_with_transient_retry(
            lambda: store.access_token_from_machine_config(
                machine_config.config_path(None),
                expected_service_api_url=selection.service_api_url,
                expected_local_connection=selection.local_connection_selected,
            ),
            is_transient=github_local_user_access.is_transient_access_failure,
        )
    except Exception as exc:  # noqa: BLE001 - every failure is one refusal
        recovery = (
            TRANSIENT_RECOVERY
            if github_local_user_access.is_transient_access_failure(exc)
            else RECONNECT_RECOVERY
        )
        raise CredentialedGitError(
            f"cannot authenticate a git operation against {https_url}: {exc}. "
            f"{recovery}"
        ) from exc
    token = str((credential or {}).get("access_token") or "")
    if not token:
        raise CredentialedGitError(
            f"cannot authenticate a git operation against {https_url}: the "
            "stored GitHub authorization returned no access token. "
            f"{RECONNECT_RECOVERY}"
        )
    return token


def _run_own_credentials(argv, cwd, env, timeout):
    """Bound the optional child and its helpers as one process group."""
    from pathlib import Path
    from yoke_cli.config import project_git_process, repo_upstream_git

    deadline = (
        timeout if timeout is not None else repo_upstream_git.network_timeout_seconds()
    )
    try:
        result = project_git_process.run_network_git(
            argv,
            cwd=Path(cwd) if cwd else None,
            env=env,
            timeout_seconds=deadline,
        )
        return subprocess.CompletedProcess(
            argv, result.returncode, result.stdout, result.stderr
        )
    except project_git_process.NetworkGitBoundaryError as exc:
        return subprocess.CompletedProcess(argv, TIMEOUT_EXIT_CODE, "", str(exc))


def configured_web_url() -> str | None:
    """Return the machine's configured GitHub web URL, or ``None``."""
    from yoke_contracts.machine_config import reader as machine_config

    try:
        github = machine_config.github_config(None)
    except machine_config.MachineConfigError:
        return None
    if not isinstance(github, Mapping):
        return None
    return str(github.get("web_url") or "") or None


def is_configured_github(url: str, web_url: str | None) -> bool:
    """Whether ``url`` names a repository on the configured GitHub origin."""
    from yoke_cli.config.project_git_remote_url import is_configured_github_remote

    try:
        return is_configured_github_remote(url, web_url=web_url)
    except Exception:  # noqa: BLE001 - an unreadable origin is not GitHub's
        return False


def _ssh_rewrite_entries(web_url: str | None) -> tuple[str, ...]:
    """Rewrite SSH origins to HTTPS so the stored header applies."""
    from yoke_contracts import github_origin

    endpoint = github_origin.validate_github_web_endpoint(web_url)
    host = str(endpoint.origin).split("://", 1)[-1]
    key = f"url.{endpoint.origin}/.insteadOf"
    return (f"{key}=git@{host}:", f"{key}=ssh://git@{host}/")


def _run(
    argv: list[str],
    *,
    cwd: str | None,
    capture: bool,
    check: bool,
    timeout: int | None,
    env: Mapping[str, str],
) -> subprocess.CompletedProcess:
    kwargs: dict[str, Any] = {
        "text": True,
        "check": check,
        "env": dict(env),
        "timeout": timeout,
    }
    if cwd:
        kwargs["cwd"] = str(cwd)
    if capture:
        kwargs["capture_output"] = True
    else:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    try:
        return terminal_detached_process.run(argv, **kwargs)
    except subprocess.TimeoutExpired as exc:
        return attribution.timeout_result(
            argv, exc, timeout=timeout, check=check,
            recovery=TRANSIENT_RECOVERY, exit_code=TIMEOUT_EXIT_CODE,
        )


__all__ = [
    "CredentialedGitError",
    "branch_policy",
    "review_access", "review_host", "review_sign_in",
    "RECONNECT_RECOVERY",
    "TRANSIENT_RECOVERY",
    "REFUSAL_EXIT_CODE",
    "TIMEOUT_EXIT_CODE",
    "configured_web_url",
    "credentialed_github_env",
    "git_environment",
    "is_configured_github",
    "resolve_token",
    "run",
    "stored_app_token",
]
