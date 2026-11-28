"""Docker/Colima-backed local Yoke core launcher."""

from __future__ import annotations

import platform
import time
from pathlib import Path
from typing import Any, Callable

from yoke_cli.local_core import docker_plan as dp
from yoke_cli.local_core import launcher_support as support
from yoke_cli.local_core import ownership, readiness
from yoke_cli.local_core import runtime as lc_runtime
from yoke_cli.local_core import state
from yoke_cli.local_core.inspection import LocalCoreInspection
from yoke_cli.local_core.runner import CommandRunner, SubprocessRunner

DEFAULT_API_PORT = dp.DEFAULT_API_PORT
DEFAULT_POSTGRES_PORT = dp.DEFAULT_POSTGRES_PORT
Issue = dp.Issue


class LocalCoreLauncher(LocalCoreInspection):
    def __init__(
        self,
        *,
        runner: CommandRunner | None = None,
        machine_home: str | None = None,
        system: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.runner = runner or SubprocessRunner()
        self.sleep = sleep
        self.machine_home = machine_home
        self.system = system or platform.system().lower()

    def build(
        self,
        *,
        checkout_path: str,
        image: str | None = None,
        api_port: int = DEFAULT_API_PORT,
        postgres_port: int = DEFAULT_POSTGRES_PORT,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        selected_image = image or dp.local_image_for_checkout(checkout_path)
        selected = dp.settings({}, selected_image, api_port, postgres_port)
        build_issues: list[Issue] = []
        plan = dp.build_plan(checkout_path, selected_image, build_issues)
        base = self._base("build", selected)
        issues, runtime = lc_runtime.preflight(self.runner, system=self.system)
        issues = [*support.checkout_issues(checkout_path), *build_issues, *issues]
        base["runtime"] = runtime
        if dry_run or issues:
            return dp.planned_payload(base, plan, dry_run, issues)
        ran = lc_runtime.run_plan(self.runner, plan, timeout=1800)
        issues = lc_runtime.issues_from_results(ran)
        if issues:
            return dp.planned_payload(base, plan, False, issues, ran)
        saved = self._save_state(
            **selected,
            source_checkout=str(Path(checkout_path).expanduser().resolve()),
            installed=True,
            last_action="build",
        )
        base.update(
            {
                "ok": True,
                "installed": True,
                "state_path": str(saved),
                "source_checkout": str(Path(checkout_path).expanduser().resolve()),
            }
        )
        return base

    def start(
        self,
        *,
        image: str | None = None,
        api_port: int | None = None,
        postgres_port: int | None = None,
        config_path: str | None = None,
        from_checkout: str | None = None,
        build: bool = False,
        start_colima: bool = False,
        admin_name: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        current = state.load_state(self.machine_home)
        image, image_issues = support.select_image(
            current,
            image=image,
            from_checkout=from_checkout,
            build=build,
            action="start",
        )
        name, name_issue = support.resolve_admin_name(self.machine_home, admin_name)
        if name_issue is not None:
            image_issues.append(name_issue)
        selected = dp.settings(current, image, api_port, postgres_port)
        base = self._base("start", selected)
        issues, runtime = lc_runtime.preflight(
            self.runner,
            system=self.system,
            start_colima=start_colima,
        )
        base["runtime"] = runtime
        owned = ownership.Ownership() if issues else ownership.survey(self.runner)
        issues = [
            *image_issues,
            *issues,
            *owned.issues,
            *lc_runtime.port_issues(
                (selected["api_port"], selected["postgres_port"]), owned.ports
            ),
        ]
        env_file = str(state.env_path(self.machine_home))
        build_cmds: list[list[str]] = []
        if build and from_checkout and image:
            build_cmds = dp.build_plan(from_checkout, image, issues)
        plan = [*build_cmds]
        if selected["image"]:
            plan.extend(
                dp.start_plan(
                    str(selected["image"]),
                    env_file=env_file,
                    api_port=selected["api_port"],
                    postgres_port=selected["postgres_port"],
                    owned_containers=owned.owned,
                    admin_name=name or "",
                )
            )
        if dry_run or issues:
            return dp.planned_payload(base, plan, dry_run, issues)
        env_path = support.write_env(self.machine_home, str(selected["image"]), name)
        ran, issues, token = self._run_start(
            selected, build_cmds, owned.owned, env_file, name
        )
        config_issue = (
            None
            if issues or token is None
            else support.configure_env(
                self.machine_home, selected["api_url"], token.stdout, config_path
            )
        )
        if config_issue is not None:
            issues.append(config_issue)
        last_action = "start_failed" if issues else "start"
        saved = self._save_state(
            **selected, env_file=str(env_path), installed=True, last_action=last_action
        )
        if issues:
            return dp.planned_payload(base, plan, False, issues, ran)
        status = self.status()
        status.update({"state_path": str(saved), "action": "start"})
        return status

    def _run_start(
        self,
        selected: dict[str, Any],
        build_cmds: list[list[str]],
        owned_containers: tuple[str, ...],
        env_file: str,
        admin_name: str,
    ) -> tuple[list[Any], list[Issue], Any]:
        """Postgres, readiness, bootstrap, admin token, then the API container.

        The token mints before the API boots, so the API finds the universe
        complete and never runs its own first-boot birth.
        """
        image = str(selected["image"])
        ran = lc_runtime.run_plan(
            self.runner,
            [
                *build_cmds,
                *dp.prepare_plan(env_file, selected["postgres_port"], owned_containers),
            ],
            timeout=1800,
        )
        issues = lc_runtime.issues_from_results(ran)
        if issues:
            return ran, issues, None
        probe, ready_issue = readiness.wait_for_postgres(self.runner, sleep=self.sleep)
        ran.append(probe)
        if ready_issue is not None:
            return ran, [ready_issue], None
        bootstrap = lc_runtime.run_plan(
            self.runner, dp.bootstrap_plan(image, env_file), timeout=1800
        )
        ran.extend(bootstrap)
        issues = lc_runtime.issues_from_results(bootstrap)
        if issues:
            return ran, issues, None
        token = support.mint_token(self.runner, self.machine_home, image, admin_name)
        ran.append(token)
        if token.returncode != 0:
            return ran, [support.token_issue(token, "bootstrap")], None
        api = lc_runtime.run_plan(
            self.runner,
            dp.api_plan(image, env_file, selected["api_port"]),
            timeout=1800,
        )
        ran.extend(api)
        issues = lc_runtime.issues_from_results(api)
        if not issues:
            api_issue = readiness.wait_for_api(self.runner, sleep=self.sleep)
            issues = [api_issue] if api_issue is not None else []
        return ran, issues, token

    def upgrade(
        self,
        *,
        image: str | None = None,
        from_checkout: str | None = None,
        build: bool = False,
        config_path: str | None = None,
        admin_name: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        current = state.load_state(self.machine_home)
        image, image_issues = support.select_image(
            current,
            image=image,
            from_checkout=from_checkout,
            build=build,
            action="upgrade",
        )
        name, name_issue = support.resolve_admin_name(self.machine_home, admin_name)
        if name_issue is not None:
            image_issues.append(name_issue)
        selected = dp.settings(current, image, None, None)
        env_file = str(state.env_path(self.machine_home))
        base = self._base("upgrade", selected)
        plan: list[list[str]] = []
        if build and from_checkout and image:
            plan.extend(dp.build_plan(from_checkout, image, image_issues))
        if selected["image"]:
            plan.extend(
                [
                    ["docker", "rm", "-f", dp.API_CONTAINER],
                    *dp.bootstrap_plan(str(selected["image"]), env_file),
                    *dp.api_plan(
                        str(selected["image"]), env_file, selected["api_port"]
                    ),
                ]
            )
        issues, runtime = lc_runtime.preflight(self.runner, system=self.system)
        issues = [*image_issues, *issues]
        base["runtime"] = runtime
        if current.get("migration_status") == "running":
            issues.append(
                dp.issue(
                    "migration_in_progress",
                    "local-core migration is already marked running",
                    "Wait for it to finish, or inspect state before retrying.",
                )
            )
        if not current.get("installed"):
            issues.append(
                dp.issue(
                    "local_core_not_installed",
                    "local-core is not installed yet",
                    "Run `yoke core build --checkout PATH` and "
                    "`yoke core start` before upgrade.",
                )
            )
        if dry_run or issues:
            return dp.planned_payload(base, plan, dry_run, issues)
        support.write_env(self.machine_home, str(selected["image"]), name)
        ran = lc_runtime.run_plan(
            self.runner,
            plan,
            timeout=1800,
            allow_missing=True,
        )
        issues = lc_runtime.issues_from_results(ran, allow_missing=True)
        token = support.mint_token(
            self.runner, self.machine_home, str(selected["image"]), name
        )
        if token.returncode != 0:
            issues.append(support.token_issue(token, "refresh"))
        config_issue = (
            None
            if issues
            else support.configure_env(
                self.machine_home,
                selected["api_url"],
                token.stdout,
                config_path,
            )
        )
        if config_issue is not None:
            issues.append(config_issue)
        self._save_state(
            **selected,
            installed=True,
            last_action="upgrade_failed" if issues else "upgrade",
        )
        return dp.planned_payload(
            base,
            plan,
            False,
            issues,
            [*ran, token],
            ok=not issues,
        )

    def _base(self, action: str, selected: dict[str, Any]) -> dict[str, Any]:
        return dp.base_payload(
            action,
            image=selected["image"],
            api_port=selected["api_port"],
            postgres_port=selected["postgres_port"],
            system=self.system,
            machine_home=self.machine_home,
        )

    def _save_state(self, **values: Any) -> Any:
        return state.save_state(
            {
                **state.load_state(self.machine_home),
                **values,
                "containers": {"api": dp.API_CONTAINER, "postgres": dp.DB_CONTAINER},
                "network": dp.NETWORK,
                "volumes": {"postgres": dp.DB_VOLUME},
            },
            machine_home=self.machine_home,
        )

    def _mark_last_action(self, action: str) -> None:
        if state.load_state(self.machine_home):
            self._save_state(last_action=action)


__all__ = ["DEFAULT_API_PORT", "DEFAULT_POSTGRES_PORT", "Issue", "LocalCoreLauncher"]
