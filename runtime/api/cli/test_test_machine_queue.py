"""Steering edits of the Test Machine queue refuse bad arguments with usage."""

import pytest

from yoke_cli.commands.adapters import test_machine_queue as cli


def test_withdraw_without_reason_prints_usage_and_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "dispatch_and_emit", lambda **_: pytest.fail("must not dispatch")
    )

    assert cli.queue_withdraw(["--session", "S", "--host", "H"]) == 2

    err = capsys.readouterr().err
    assert "Usage: " + cli.WITHDRAW_USAGE in err
    assert "Traceback" not in err
