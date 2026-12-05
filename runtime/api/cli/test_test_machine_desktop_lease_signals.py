"""A stop signal inside an owned host lease still releases that lease."""

import signal
from types import SimpleNamespace

import pytest

from yoke_cli.commands import test_machine_desktop_lease as custody
from yoke_core.domain import cloud_machine_power


def _run(monkeypatch, lease, signum=None):
    events = []

    def dispatch(**kw):
        events.append(kw["function_id"])
        return SimpleNamespace(success=True, result={"claim_id": 12}, error=None)

    monkeypatch.setattr(custody.dispatcher, "call_dispatcher", dispatch)
    monkeypatch.setattr(cloud_machine_power, "power_on", lambda *a, **k: None)
    with custody.desktop_lease(
        project="acme",
        test_machine="lab",
        settings={"cloud_instance_id": "stopped"},
        actor=SimpleNamespace(session_id="own"),
        reason="exec",
        detail={"active_lease": lease},
    ):
        handlers = {
            getattr(signal, name): signal.getsignal(getattr(signal, name))
            for name in ("SIGTERM", "SIGHUP")
            if hasattr(signal, name)
        }
        if signum is not None:
            # On Windows os.kill(SIGTERM) would terminate the test worker.
            signal.raise_signal(signum)
    return events, handlers


@pytest.mark.parametrize(
    "signum",
    [
        signal.SIGTERM,
        pytest.param(
            getattr(signal, "SIGHUP", None),
            marks=pytest.mark.posix_only(reason="Windows has no SIGHUP"),
        ),
    ],
)
def test_stop_signal_in_owned_lease_exits_and_releases(monkeypatch, signum):
    before = signal.getsignal(signum)
    events = []
    monkeypatch.setattr(
        custody, "_report_holdover", lambda *a: events.append("reported")
    )
    with pytest.raises(SystemExit) as stopped:
        _run(monkeypatch, None, signum)
    assert stopped.value.code == 128 + signum
    assert events == ["reported"]
    assert signal.getsignal(signum) is before


def test_owned_lease_release_follows_the_signal(monkeypatch):
    with pytest.raises(SystemExit):
        events, _ = _run(monkeypatch, None, signal.SIGTERM)
    # Re-run without a signal to read the call order the release keeps.
    events, handlers = _run(monkeypatch, None)
    assert "claims.coordination_claim.release" in events
    assert handlers[signal.SIGTERM] not in (signal.SIG_DFL, signal.SIG_IGN)


def test_borrowed_lease_installs_no_handler(monkeypatch):
    before = signal.getsignal(signal.SIGTERM)
    _, handlers = _run(monkeypatch, {"id": 12, "session_id": "own"})
    assert handlers[signal.SIGTERM] is before
