"""Doctor's machine-local, shared harness-setup check and repair."""

from yoke_contracts.harness_machine_hooks import installed_machine_hooks
from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector
from yoke_contracts.runtime_ports.harness_setup_reconcile import get_harness_setup_reconcile
from yoke_contracts.runtime_ports.session_relay_harness_reconcile import get_session_relay_harness_reconcile
from yoke_contracts.runtime_ports.session_relay_surface_probes import get_session_relay_surface_probes


probe_surface = get_session_relay_surface_probes().probe_surface
resolve_native_cli = get_session_relay_surface_probes().resolve_native_cli


connected_state_path = get_session_relay_harness_reconcile().connected_state_path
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
    # The relay's recorded failure is history from its own earlier pass; Doctor
    # reports only this live pass so a stale reason never reads as current.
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
    # Rows that passed can still carry something to find later, such as a
    # person's earlier file Yoke kept as a backup.
    kept = [row.line() for row in result.rows if row.outcome not in ("refused", "failed") and row.detail]
    rec.record(
        SLUG,
        TITLE,
        "PASS" if harnesses else "N/A",
        "\n".join([f"{', '.join(harnesses)}; {len(targets)} targets{unconnected}", *kept])
        if harnesses
        else "No harness home is configured; no files were created.",
    )
