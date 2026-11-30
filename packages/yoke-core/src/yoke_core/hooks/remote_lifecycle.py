"""Server-side session lifecycle for relayed hook events.

``session_dispatch`` is delegated to the relay client, but on no-checkout
machines the client-side evaluation no-ops (not a Yoke target) — when
this server half didn't exist, no such relayed session could ever end and
the active set grew monotonically. SessionEnd
runs the bounded holdings-guarded end cleanup here. Stop ends only a turn,
so it ends no session: where no SessionEnd fires, a verified process death
or the stale sweep ends it. SessionStart runs
the stale-session reap so abandoned actives get swept somewhere. The
client-side dispatch runs that same reap for a control plane it can open
(:mod:`yoke_core.hooks.session_start_stale_cleanup`), so a machine whose
control plane is a local Postgres sweeps there instead; a relayed machine
has no local database to open, which is why the reap also lives here.
Checkout machines may run both halves — the
guarded cleanup and the reap are idempotent. Best-effort by contract:
lifecycle must never break hook transport.
"""

from __future__ import annotations

__all__ = ["run_remote_session_lifecycle"]


def run_remote_session_lifecycle(
    event_name: str, context, *, connection_factory=None
) -> None:
    """Run the lifecycle side effect for one relayed event, never raising."""
    try:
        if event_name == "SessionEnd":
            from yoke_core.hooks.session_end_cleanup import (
                run_session_end_cleanup_in_process,
            )

            options = (
                {}
                if connection_factory is None
                else {
                    "_connect": lambda _timeout: connection_factory(),
                }
            )
            run_session_end_cleanup_in_process(
                context.session_id,
                executor=context.executor_family,
                event_source=event_name,
                **options,
            )
        elif event_name == "SessionStart":
            from yoke_core.domain.db_helpers import connect
            from yoke_core.domain.sessions_cleanup import (
                clean_stale_harness_sessions,
            )

            conn = (connection_factory or connect)()
            try:
                clean_stale_harness_sessions(conn)
            finally:
                conn.close()
    except Exception:
        return
