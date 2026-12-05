"""Session-hook dispatches on a local universe register only their own domains.

A cold Windows resident spent most of the first prompt's budget importing the
whole handler catalog. The anchor liveness probe that SessionStart runs and
the orientation's setup-facts read that the prompt runs are the only
in-process dispatches on those paths. Each registers just its domain, so the
catalog never loads. A new dispatch on these paths to a domain nobody
registered would take the dispatcher's full-load branch; this test fails on
that branch, so the regression cannot fall back silently in production.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap

_PROBE = textwrap.dedent(
    """
    import json, sys
    from yoke_cli.commands import local_dispatch_preload as preload
    from yoke_cli.transport import https

    # A local universe: no HTTPS connection, not protected, already converged.
    https.resolve_https_connection = lambda *args, **kwargs: None
    preload._active_connection_is_protected_postgres = lambda: False
    preload._converge_local_universe = lambda: None

    from yoke_core.domain import handler_registry_runtime, yoke_function_dispatch

    full_loads, dispatched = [], []
    handler_registry_runtime.ensure_handlers_registered = lambda: full_loads.append(1)
    real_dispatch = yoke_function_dispatch.dispatch

    def recording_dispatch(request, *args, **kwargs):
        dispatched.append(request.function)
        return real_dispatch(request, *args, **kwargs)

    yoke_function_dispatch.dispatch = recording_dispatch

    from yoke_cli.config import setup_facts_summary
    from yoke_cli.transport.session_liveness import contender_is_live

    contender_is_live("cold-session")  # SessionStart's anchor write
    setup_facts_summary.read_project(sys.argv[1], project=1)  # the prompt

    from yoke_core.domain import yoke_function_registry

    print(json.dumps({
        "catalog_imported": "yoke_core.domain.handlers.__init_register__" in sys.modules,
        "full_loads": len(full_loads),
        "dispatched": dispatched,
        "domains": sorted(yoke_function_registry.registered_domains()),
    }))
    """
)


def test_session_start_and_prompt_dispatches_never_load_the_handler_catalog(
    tmp_path,
) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE, str(tmp_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(result.stdout.strip().splitlines()[-1])

    assert report["dispatched"] == ["sessions.list", "onboard.checklist.get"], (
        report,
        result.stderr,
    )
    assert report["full_loads"] == 0, report
    assert report["catalog_imported"] is False, report
    assert report["domains"] == [
        "yoke_core.domain.handlers._register_onboard_checklist",
        "yoke_core.domain.handlers._register_sessions",
    ]
