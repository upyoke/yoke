"""Column parity between fresh and boot-converged control-plane schemas.

``CREATE TABLE IF NOT EXISTS`` leaves an existing table untouched. A column
added only to a table's create statement therefore reaches fresh databases but
not databases that already hold the table. This degradation sweep removes each
column PostgreSQL can drop without an explicit ``CASCADE`` and proves that the
real boot converge restores the complete fresh column map.
"""

from __future__ import annotations

from runtime.api.domain.boot_schema_column_convergence_test_support import (
    _apply_complete_control_plane_schema as _apply_complete_control_plane_schema,
    _column_map as _column_map,
    _record_boot_column_lookups as _record_boot_column_lookups,
)


import hashlib
from pathlib import Path

from psycopg import Error, sql

from runtime.api.fixtures.file_test_db import connect_test_db, init_test_db
from yoke_core.domain.schema_init import converge_core_schema


_DROP_SAVEPOINT = "boot_schema_column_degradation"
_INCIDENT_COLUMN = ("session_launch_attempts", "batch_id")
_MACHINE_CREDENTIALS_MIGRATION = "0040_machine_credentials_and_retirement"
_MACHINE_CREDENTIAL_COLUMNS = frozenset(
    {
        ("api_tokens", "machine_id"),
        ("machines", "retired_at"),
        ("machines", "retired_by_actor_id"),
        ("session_relays", "credential_presence"),
    }
)
# Columns delivered by ordered history with a data or key transformation are
# current baseline columns on a newborn database, but intentionally have no
# additive lookup. Their migration suites prove convergence from the prior
# shape; this sweep must neither classify them as born-with nor drop them after
# their ledger entry has already been recorded.
_HISTORY_CONVERGED_COLUMNS = frozenset(
    {
        *_MACHINE_CREDENTIAL_COLUMNS,
        ("test_machine_verifications", "test_machine_id"),
        ("test_machine_operation_receipts", "test_machine_id"),
        ("harness_sessions", "execution_level"),
        ("qa_plan_executions", "test_machine_lease_id"),
        # 0113 backfills shipped|operator from published_by_actor_id.
        ("model_reference_revisions", "source"),
    }
)
# Digest of columns that shipped with their table and therefore have no
# additive converge lookup. Update only when introducing a new table, or when
# a governed migration retires a born-with column; a new column on an existing
# table must instead restore through boot convergence and leave this digest
# unchanged. Current value drops the addressed-delivery table and the
# decision-request blocking flag, both retired by an ordered history entry,
# adds the decision-record table each approval decision lands in, the
# per-machine Overview activation latch table (overview_machine_activation_facts),
# the machine-local evidence fetch table, whose every column ships with the
# table itself: the request, the lease the owning relay takes on it, and the
# bounded answer that comes back, the per-operation test-machine receipt
# table (test_machine_operation_receipts), which records what was last done to
# a machine beside the verification row that decides its readiness, and the
# machines table — one row per registered Yoke machine, net-new and
# pure-additive, so every column is born with it — the landing-record and
# per-project landing refresh tables, which introduce durable queue observations and a
# shared server-side refresh cadence without altering an existing table, and
# the pending-CI-wait table (session_ci_run_waits), where every column
# describes one run a session is owed the verdict for: who dispatched it,
# which run it is, and how far the observing sweep has got with it, and the
# Stop-hold ledger (session_promised_work_holds), a net-new table whose four
# columns are the pair it is keyed by plus how often that pair has been held
# and when it last was, and the deployment-stage receipt table, whose complete
# row is allocated before dispatch and settled with observed target evidence.
# It also adds the item-landing history table (item_landings), one append-only
# row per landing an item made, net-new and pure-additive, so every column is
# born with it. The model-reference revision table is likewise net-new; its
# complete immutable publication row is born with the table.
# The current value also drops the actor label
# projection, whose every column was born with it and which an ordered
# history entry retires in favour of one actors.name column; that name
# column is NOT here, because it lands on an existing table and therefore
# restores through boot convergence like any other additive column.
# The anonymous collector's disposable rate-limit table is net-new; its
# client key, window start and request count are born with that table.
# Browser admission links add one table whose selector, hashed secret, actor,
# expiry and consumption state are all born with that table.
# Pending machine-authorization columns ship with their new table except
# client_key, which has an additive boot lookup. Machine sign-in rate counters
# are born with their separate request-budget table.
# Attribution redemption tombstones introduce a new table; organization,
# single-use nonce and expiry columns are all born with that table.
# The session grouping column harness_sessions.execution_level is delivered by
# an ordered history entry that renames the earlier born-with spelling in place.
# The universe settings table is net-new; its key, value and update stamp are
# all born with that table.
# The visitor link table (actor_visitor_links) is net-new; its visitor id,
# owning actor, link stamp and refusal record are all born with that table.
# The Test Machine waiting line (qa_test_machine_waits) is net-new; every waiter,
# turn and settlement column is born with that table. An ordered history entry
# moves the retired qa_host_waits line into it and drops the old table.
# An ordered history entry retires event_registry's born-with status,
# added_in and context_schema columns; the code event catalog owns the rest.
# The re-land attempt table (merge_queue_landing_attempts) is net-new; its
# item, pull request, arming episode and open/close record are born with it.
# An ordered history entry retires the born-with task file table
# (epic_task_files) and epic_tasks' scope_state and scope_finalized_at: each
# task body's Files Touched section is now its only file list.
# The release phase timing table (deployment_run_timings) is net-new; its run,
# scope batch and sequence, step, phase, clock and record are born with it.
# Teammate invite codes introduce a net-new hash-only table; its actor, role,
# request identity and lifecycle clocks are all born with that table.
# QA execution adoption receipts add one table; its full audit row is born with it.
# QA execution reconciliation receipts add one table; its audit row is born with it.
# Owed QA settlement follow-ups add one table; its queue row is born with it.
# An ordered history entry renames qa_plan_executions' born-with
# machine_lease_id to test_machine_lease_id, so neither spelling is born-with.
# audiences, audience_rules and inbox_posts are new tables with complete
# born-with rows. The ordered audience migration retires the replaced
# authority tables; decision_requests.audience_id has an additive boot lookup.
# Timed self-wakes add a new table whose seven columns are born with it.
# Boot convergence now creates shepherd_verdicts, caveat_dispositions and
# item_dependencies, so their columns are born with them except the two
# dependency metadata columns, which keep an additive boot lookup.
# deployment_preview_environments.env_type converges additively on boot.
# Test Machines are born with the universe registry and retire project receipt keys.
# Scheduled prune receipts add universe_prune_receipts, whose thirteen columns
# are born with it.
_BORN_WITH_COLUMN_DIGEST = (
    "2f5afb74d1ac01c161e0ce1ed78c4012d98f6155b3cf27bee043aa4f3e1a0bcd"
)


def _drop_without_cascade(conn, table: str, column: str) -> bool:
    """Drop one independent column, or report a dependency-protected skip."""
    conn.execute(sql.SQL("SAVEPOINT {}").format(sql.Identifier(_DROP_SAVEPOINT)))
    try:
        conn.execute(
            sql.SQL("ALTER TABLE {} DROP COLUMN {}").format(
                sql.Identifier(table),
                sql.Identifier(column),
            )
        )
    except Error:
        conn.execute(
            sql.SQL("ROLLBACK TO SAVEPOINT {}").format(sql.Identifier(_DROP_SAVEPOINT))
        )
        conn.execute(
            sql.SQL("RELEASE SAVEPOINT {}").format(sql.Identifier(_DROP_SAVEPOINT))
        )
        conn.commit()
        return False
    conn.execute(
        sql.SQL("RELEASE SAVEPOINT {}").format(sql.Identifier(_DROP_SAVEPOINT))
    )
    conn.commit()
    return True


def _column_pair_digest(columns: set[tuple[str, str]]) -> str:
    payload = "\n".join(f"{table}.{column}" for table, column in sorted(columns))
    return hashlib.sha256(payload.encode()).hexdigest()


def test_every_droppable_boot_schema_column_converges(
    tmp_path: Path,
    monkeypatch,
) -> None:
    with init_test_db(
        tmp_path,
        apply_schema=_apply_complete_control_plane_schema,
    ) as db_path:
        conn = connect_test_db(db_path)
        try:
            fresh_columns = _column_map(conn)
            all_columns = {
                (table, column)
                for table, columns in fresh_columns.items()
                for column in columns
            }
            boot_lookups = _record_boot_column_lookups(conn, monkeypatch)

            assert _HISTORY_CONVERGED_COLUMNS <= all_columns, (
                "history-managed columns are absent from the current baseline: "
                f"{sorted(_HISTORY_CONVERGED_COLUMNS - all_columns)}"
            )
            assert _HISTORY_CONVERGED_COLUMNS.isdisjoint(boot_lookups), (
                "history-managed columns also have an additive converge path: "
                f"{sorted(_HISTORY_CONVERGED_COLUMNS & boot_lookups)}"
            )
            born_with = all_columns - boot_lookups - _HISTORY_CONVERGED_COLUMNS
            born_with_digest = _column_pair_digest(born_with)
            assert born_with_digest == _BORN_WITH_COLUMN_DIGEST, (
                "create-only columns changed; add boot convergence for columns on "
                "existing tables or justify a newly introduced table; "
                f"digest={born_with_digest}: {sorted(born_with)}"
            )

            expected_additive = all_columns & boot_lookups
            dropped = {
                pair
                for pair in sorted(expected_additive)
                if _drop_without_cascade(conn, *pair)
            }
            assert dropped, "the degradation sweep did not exercise any columns"
            assert _INCIDENT_COLUMN in dropped

            converge_core_schema(conn)

            assert _column_map(conn) == fresh_columns, (
                "boot converge did not restore the fresh column map after dropping "
                f"additive candidates: {sorted(dropped)}"
            )
        finally:
            conn.close()
