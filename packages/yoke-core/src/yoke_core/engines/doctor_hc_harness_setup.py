"""Doctor's machine-local, shared harness-setup check and repair."""

from yoke_contracts.harness_machine_hooks import installed_machine_hooks
from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector
from yoke_contracts.runtime_ports.harness_setup_reconcile import get_harness_setup_reconcile
from yoke_contracts.runtime_ports.session_relay_harness_reconcile import get_session_relay_harness_reconcile
from yoke_contracts.runtime_ports.session_relay_surface_probes import get_session_relay_surface_probes


probe_surface = get_session_relay_surface_probes().probe_surface
resolve_native_cli = get_session_relay_surface_probes().resolve_native_cli


connected_state_path = get_session_relay_harness_reconcile().connected_state_path
read_reconcile_state = get_session_relay_harness_reconcile().read_reconcile_state
remember_reconcile_result = get_session_relay_harness_reconcile().remember_reconcile_result


inspect_harness_setup = get_harness_setup_reconcile().inspect_harness_setup
reconcile_harness_setup = get_harness_setup_reconcile().reconcile_harness_setup

SLUG = "harness-setup"
TITLE = "Every registered checkout and lane has its harness configuration set up"
RECOVERY = "Run `yoke doctor run --only harness-setup --fix`."


def codex_home_without_codex() -> str:
    spec = next((s for s in installed_machine_hooks() if s.harness_id == "codex"), None)
    if (
        spec
        and not resolve_native_cli("codex")
        and probe_surface("codex-desktop").verdict == "missing"
    ):
        return (
            f"codex_home_without_codex: {spec.home_path()}. If you never installed "
            f"Codex, remove {spec.home_path()}; otherwise open Codex once."
        )
    return ""


def hc_harness_setup(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    result = reconcile_harness_setup() if args.fix else inspect_harness_setup()
    problems = [
        row.line() for row in result.rows if row.outcome in ("refused", "failed")
    ]
    # Relay standing is per connection: an unconnected machine has none to
    # record or read, and its local result stands on its own.
    relay_state = connected_state_path()
    if args.fix and relay_state is not None:
        try:
            remember_reconcile_result(result)
        except OSError as exc:
            problems.append(
                f"harness_reconcile_state_unwritable: {exc}; repair relay state permissions."
            )
    # The relay reconciles on its own clock, so its recorded failure can predate
    # files an installer wrote since; it counts only while this live pass still
    # finds a problem.
    state = read_reconcile_state(relay_state) if relay_state is not None else {}
    if problems and state.get("failure"):
        problems.append(f"relay_last_reconcile_failed: {state['failure']}")
    orphan = codex_home_without_codex()
    if orphan:
        problems.append(orphan)
    if problems:
        rec.record(SLUG, TITLE, "FAIL", "\n".join([*problems, RECOVERY]))
        return
    harnesses = [s.harness_id for s in installed_machine_hooks()]
    targets = {
        r.target_path
        for r in result.rows
        if r.facet == "folder_trust" and r.outcome != "skipped_no_home"
    }
    unconnected = (
        "; no Yoke connection is selected, so relay standing was not recorded"
        if relay_state is None
        else ""
    )
    rec.record(
        SLUG,
        TITLE,
        "PASS" if harnesses else "N/A",
        f"{', '.join(harnesses)}; {len(targets)} targets{unconnected}"
        if harnesses
        else "No harness home is configured; no files were created.",
    )
