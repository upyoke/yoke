"""An in-turn watch ends early only while its child can safely be resumed."""

from __future__ import annotations

import io
import json
import os
import sys
import time

import pytest

from yoke_core.domain import watch_runner
from yoke_core.domain.watch_message_yield import MESSAGE_YIELD_ENV, MessageYield
from yoke_core.domain.watch_throttle import Classification, LineClass
from yoke_core.tools import (
    _watch_message_yield,
    watch_ci_run,
    watch_pytest,
    watch_qa_case,
    watch_qa_plan,
)
from yoke_core.tools._watch_qa_case_phase import CiPollPhase
from yoke_core.tools._watch_wait_mode import WatchWaitMode

RUN = "# qa case run: requirement=7 attached run=42 https://example.test/42\n"
POLL = "  Workflow status: in_progress (elapsed: 0s, next poll: 60s)\n"
ENDED = "# qa case run: requirement=7 run=42 polling ended; handling its result\n"


class _Pump:
    """Deliver one pulse answer on every loop wake."""

    def __init__(self, message_yield: MessageYield, count: int) -> None:
        self._yield, self._count = message_yield, count

    def tick(self) -> None:
        self._yield.note_pulse({"deliverable_messages": self._count})


def _yield(**kwargs) -> MessageYield:
    return MessageYield(
        args=["HEAD"], resume_command=lambda args: f"resume {' '.join(args)}", **kwargs
    )


def _run(tmp_path, program, message_yield, *, count=1, kind="ci_run"):
    out = io.StringIO()
    code = watch_runner.run_watcher(
        argv=[sys.executable, "-c", program],
        classifier=lambda line: Classification(
            LineClass.SUMMARY if line.startswith("{") else LineClass.NOISE
        ),
        raw_capture=tmp_path / "raw.log",
        progress_capture=tmp_path / "progress.log",
        kind=kind,
        stdout_stream=out,
        liveness=_Pump(message_yield, count),
        message_yield=message_yield,
        timeout_seconds=20,
    )
    return code, out.getvalue()


def test_a_ready_watch_reaps_its_child_and_prints_the_resume_line(tmp_path) -> None:
    pid_file = tmp_path / "pid"
    program = (
        "import os, time, pathlib\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "print('polling', flush=True)\n"
        "time.sleep(60)\n"
    )
    code, out = _run(tmp_path, program, _yield(ready=True))
    assert code == watch_runner.MESSAGE_YIELD_EXIT == 75
    notice, footer = out.splitlines()[-2:]
    assert notice == (
        "# watch_ci_run message_pending: 1 Fleet message(s) wait for this "
        "session; resume with: resume HEAD"
    )
    assert footer.startswith("# watch_ci_run exit=75 raw=")
    if pid_file.exists() and os.name != "nt":
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)


def test_no_waiting_message_lets_the_child_finish(tmp_path) -> None:
    code, out = _run(tmp_path, "raise SystemExit(4)", _yield(ready=True), count=0)
    assert code == 4
    assert "message_pending" not in out


def test_a_gate_yields_only_inside_its_poll_phase(tmp_path) -> None:
    program = (
        "import sys, time\n"
        f"sys.stdout.write({RUN!r}); sys.stdout.flush(); time.sleep(0.3)\n"
        "sys.stdout.write('recorded the wait\\n'); sys.stdout.flush()\n"
        f"time.sleep(0.3); sys.stdout.write({POLL!r}); sys.stdout.flush()\n"
        "time.sleep(60)\n"
    )
    code, _out = _run(tmp_path, program, _yield(readiness=CiPollPhase()))
    assert code == 75
    raw = (tmp_path / "raw.log").read_text()
    assert "recorded the wait" in raw and "Workflow status" in raw


def test_a_local_case_finishes_with_messages_waiting(tmp_path) -> None:
    program = f"import sys, time; sys.stdout.write({POLL!r}); time.sleep(0.3)"
    code, out = _run(tmp_path, program, _yield(readiness=CiPollPhase()))
    assert code == 0
    assert "message_pending" not in out


def test_the_poll_phase_needs_a_covering_run_and_closes_when_polling_ends() -> None:
    phase = CiPollPhase()
    # A local command and a standalone run name no covering run.
    assert phase(POLL) is None
    assert phase(RUN) is False
    assert phase("other output\n") is None
    assert phase(POLL) is True
    assert phase(ENDED) is False
    assert phase(POLL) is True


def test_an_engine_yields_for_itself_and_supplies_its_resume_arguments(
    tmp_path,
) -> None:
    result = {
        "state": "message_pending",
        "deliverable_messages": 2,
        "resume_args": ["--resume-execution-id", "E"],
    }
    program = (
        "import os, time\n"
        "time.sleep(0.3)\n"
        f"assert os.environ[{MESSAGE_YIELD_ENV!r}]\n"
        f"print({json.dumps(result)!r})\n"
        "raise SystemExit(75)\n"
    )
    started = time.monotonic()
    code, out = _run(tmp_path, program, _yield(engine_side=True), kind="qa_plan")
    assert code == 75
    assert time.monotonic() - started >= 0.3
    assert (
        "# watch_qa_plan message_pending: 2 Fleet message(s) wait for this "
        "session; resume with: resume --resume-execution-id E\n" in out
    )


def test_only_an_engine_side_child_sees_the_yield_instant() -> None:
    assert _yield(ready=True).child_environment({"A": "1"}) == {"A": "1"}
    engine = _yield(engine_side=True)
    assert engine.child_environment({})[MESSAGE_YIELD_ENV] == engine.since
    assert engine.pulse_payload() == {}


@pytest.mark.parametrize(
    ("watcher", "args"),
    [
        (watch_ci_run, ["--", "HEAD"]),
        (watch_qa_case, ["--", "--requirement-id", "7"]),
        (watch_qa_plan, ["--", "--item", "X", "--transition", "t"]),
    ],
)
@pytest.mark.parametrize("mode", ["in-turn", "background-wake"])
def test_only_an_in_turn_wait_gets_a_yield(
    monkeypatch, tmp_path, watcher, args, mode
) -> None:
    monkeypatch.setattr(
        _watch_message_yield,
        "resolve_wait_mode",
        lambda: WatchWaitMode(name=mode, reason="test"),
    )
    seen = {}
    monkeypatch.setattr(
        watch_runner, "run_watcher", lambda **kwargs: seen.update(kwargs) or 0
    )
    captures = [
        "--raw-capture",
        str(tmp_path / "raw"),
        "--progress-capture",
        str(tmp_path / "progress"),
    ]
    assert watcher.main([*captures, *args]) == 0
    message_yield = seen["message_yield"]
    if mode == "background-wake":
        assert message_yield is None
        return
    assert message_yield is not None
    message_yield.yielded = True
    resume = message_yield.notice("kind", None)
    assert f"--print-streaming-pair -- {' '.join(args[1:])}\n" in resume
    assert "--raw-capture" not in resume


def test_other_watch_kinds_never_ask_for_a_yield() -> None:
    assert not hasattr(watch_pytest, "_watch_message_yield")
