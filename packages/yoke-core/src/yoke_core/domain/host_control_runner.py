"""Approved adapter boundary for secret-consuming host_control execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Protocol, Sequence

from yoke_contracts.machine_config.capability_secrets import (
    TEST_MACHINE_SECRET_KEYS,
)
from yoke_contracts.machine_config.test_machine import (
    TestMachineCapabilityError,
    validate_test_machine_settings,
)
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_contracts.qa_mission_scratch import MissionHostOperations
from yoke_contracts.test_machine_types import HostActionResult

from yoke_contracts.machine_config.capability_secret_store import (
    test_machine_secret_path,
    read_test_machine_secret,
)
from yoke_core.domain.project_identity import resolve_project
from yoke_core.domain.machine_qa_host_rows import (
    select_test_machine_row,
    test_machine_rows,
)

if TYPE_CHECKING:
    from yoke_core.domain.machine_qa_fixture_operations import (
        MachineQaFixtureOperationRunner,
    )


class HostControl(MissionHostOperations, Protocol):
    """Structured operations an approved controlled-host adapter implements."""

    home: str
    shell: str
    xdg_bin_home: str | None
    golden_baseline_path: str | None

    def check_connection(self) -> HostActionResult: ...

    def check_terminal_bridge(self) -> HostActionResult: ...

    def read_text(self, path: str) -> str | None: ...

    def write_text(self, path: str, content: str) -> None: ...

    def copy_file_to(
        self, path: str, destination: Path, *, max_bytes: int, refused_root: str
    ) -> int: ...

    def create_fixture_operation_runner(
        self,
    ) -> "MachineQaFixtureOperationRunner": ...

    def reset_installer_test_host(self) -> HostActionResult: ...

    def prove_user_equivalent(self) -> HostActionResult: ...

    def probe_path(self, surface: str) -> Sequence[str]: ...

    def run_command(
        self,
        argv: Sequence[str],
        *,
        required_session_context: str | None = None,
        timeout: int = 60,
    ) -> Any: ...

    def run_terminal_case(
        self,
        *,
        entry_surface: str,
        required_completion: str,
        steps: Sequence[Mapping[str, Any]],
        capture_checkpoints: Sequence[str],
    ) -> HostActionResult: ...

    def run_terminal_recipe(
        self,
        *,
        entry_surface: str,
        required_completion: str,
        config: Mapping[str, Any],
        progress_callback: Callable[[], None] | None = None,
        allowed_operator_urls: Sequence[str] = (),
    ) -> HostActionResult: ...

    def run_machine_assertions(
        self,
        assertions: Sequence[Mapping[str, Any]],
    ) -> HostActionResult: ...


@dataclass(frozen=True, repr=False)
class TestMachineMaterial:
    """Capability material passed only to an approved adapter factory.

    The ``TestMachine`` prefix names the QA test-machine capability, not a
    pytest test case. ``__test__ = False`` opts the class out of pytest's
    ``Test*`` naming heuristic so importing it into a test module does not
    raise ``PytestCollectionWarning``.
    """

    __test__ = False

    project_id: int
    project: str
    settings: dict[str, str]
    secrets: dict[str, str]
    secret_paths: dict[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:
        return (
            "TestMachineMaterial("
            f"project_id={self.project_id}, project={self.project!r}, "
            f"settings={self.settings!r}, secret_keys={sorted(self.secrets)!r})"
        )


@dataclass(frozen=True)
class TestMachineContract:
    """Secret-free capability settings issued by the control plane.

    ``__test__ = False`` for the same reason as ``TestMachineMaterial``.
    """

    __test__ = False

    project_id: int
    project: str
    settings: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "project": self.project,
            "settings": dict(self.settings),
        }


HostControlFactory = Callable[[TestMachineMaterial], HostControl]
_factory: HostControlFactory | None = None


def register_host_control_factory(factory: HostControlFactory) -> None:
    """Register the process-local approved host adapter composition."""
    global _factory
    _factory = factory


def clear_host_control_factory() -> None:
    """Remove the process-local adapter composition (tests and shutdown)."""
    global _factory
    _factory = None


def load_test_machine_contract(
    conn: Any,
    *,
    project: str,
    test_machine: str | None = None,
) -> TestMachineContract:
    """Resolve server-authoritative settings without touching local secrets."""
    identity = resolve_project(conn, project, required=False)
    if identity is None:
        raise TestMachineCapabilityError(f"project {project!r} not found")
    selected = select_test_machine_row(conn, test_machine=test_machine)
    return TestMachineContract(
        project_id=int(identity.id),
        project=identity.slug,
        settings=selected.settings,
    )


def list_test_machine_contracts(
    conn: Any,
    *,
    project: str,
) -> list[TestMachineContract]:
    """Return every machine contract in deterministic resource-name order."""
    identity = resolve_project(conn, project, required=False)
    if identity is None:
        raise TestMachineCapabilityError(f"project {project!r} not found")
    return [
        TestMachineContract(
            project_id=int(identity.id),
            project=identity.slug,
            settings=row.settings,
        )
        for row in test_machine_rows(conn)
    ]


def _controller_label() -> str:
    import socket

    from yoke_contracts.machine_config.runtime import machine_id

    try:
        registered = machine_id()
    except Exception:  # noqa: BLE001 - the label only names this controller.
        registered = None
    host = socket.gethostname()
    return f"{host} (Machine {registered})" if registered else host


def local_test_machine_credentials(
    name: str,
) -> tuple[dict[str, str], dict[str, str]]:
    """Read *name*'s host-control credentials from this controller, or refuse.

    Only the controller's own store holds them, and the server cannot see it,
    so the refusal names the relaunch on a controller that does.
    """
    secrets: dict[str, str] = {}
    secret_paths: dict[str, str] = {}
    missing: list[str] = []
    for key in sorted(TEST_MACHINE_SECRET_KEYS):
        value = read_test_machine_secret(name, key)
        if value is None:
            missing.append(key)
        else:
            secrets[key] = value
            secret_paths[key] = str(test_machine_secret_path(name, key))
    if missing:
        keys = ", ".join(missing)
        raise HostControlLocalError(
            code="host_control_credential_missing",
            phase="credential_materialization",
            detail=f"controller {_controller_label()} does not hold Test Machine "
            f"{name}'s host-control credential: {keys}; no host was contacted",
            recovery_hint=(
                "Run it from a Machine that holds the credential: relaunch a QA "
                "walker with a new attempt and `--machine MACHINE_ID` (`yoke "
                "machine list`) on `yoke session-control launch create`, or store "
                f"it here with `yoke test-machine secret set --test-machine {name} "
                f"--key {missing[0]} --value-stdin` and retry."
            ),
        )
    return secrets, secret_paths


def materialize_test_machine_contract(
    contract: TestMachineContract | Mapping[str, Any],
) -> TestMachineMaterial:
    """Attach the one required credential on the executing client machine."""
    if isinstance(contract, TestMachineContract):
        normalized = contract
    else:
        try:
            normalized = TestMachineContract(
                project_id=int(contract["project_id"]),
                project=str(contract["project"]),
                settings=validate_test_machine_settings(
                    dict(contract["settings"]),
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TestMachineCapabilityError(
                f"host-control contract contains invalid project settings: {exc}"
            ) from exc
    name = normalized.settings["resource_name"]
    secrets, secret_paths = local_test_machine_credentials(name)
    if normalized.settings.get("os") in {"linux", "wsl"}:
        from yoke_contracts.machine_config.desktop_access import DESKTOP_PASSWORD_KEY

        password = read_test_machine_secret(name, DESKTOP_PASSWORD_KEY)
        if password is not None:
            secrets[DESKTOP_PASSWORD_KEY] = password
    return TestMachineMaterial(
        project_id=normalized.project_id,
        project=normalized.project,
        settings=normalized.settings,
        secrets=secrets,
        secret_paths=secret_paths,
    )


def materialize_test_machine(
    conn: Any,
    *,
    project: str,
    test_machine: str | None = None,
) -> TestMachineMaterial:
    """Resolve settings and required machine-local secrets for local execution."""
    return materialize_test_machine_contract(
        load_test_machine_contract(conn, project=project, test_machine=test_machine),
    )


def resolve_contract_host_control(
    contract: TestMachineContract | Mapping[str, Any],
) -> tuple[HostControl, TestMachineMaterial]:
    """Materialize a server-issued contract on the credential-owning machine.

    A cloud Test Machine is started here, before its first host command.
    """
    if _factory is None:
        raise HostControlLocalError(
            code="host_control_runner_unavailable",
            phase="runner_registration",
            detail="host_control runner is not registered on the executing machine",
            recovery_hint="Run the operation through the registered Yoke CLI command.",
        )
    material = materialize_test_machine_contract(contract)
    from yoke_core.domain.cloud_machine_power import power_on

    power_on(material.project, material.settings)
    try:
        control = _factory(material)
    except HostControlLocalError:
        raise
    except (OSError, RuntimeError) as exc:
        raise HostControlLocalError(
            code="host_control_setup_failed",
            phase="host_control_setup",
            detail=f"The Test Machine adapter failed to initialize ({type(exc).__name__}).",
            recovery_hint="Check the controller's SSH setup and the Test Machine's registered route, then retry.",
        ) from exc
    return control, material


__all__ = [
    "HostActionResult",
    "HostControl",
    "HostControlFactory",
    "TestMachineContract",
    "TestMachineMaterial",
    "clear_host_control_factory",
    "load_test_machine_contract",
    "list_test_machine_contracts",
    "local_test_machine_credentials",
    "materialize_test_machine",
    "materialize_test_machine_contract",
    "register_host_control_factory",
    "resolve_contract_host_control",
]
