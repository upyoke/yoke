"""The relay reads its person's gh/glab requests, and waits out a network still coming up."""

from pathlib import Path
from types import SimpleNamespace

from yoke_contracts.review_request import OPEN, ReviewHostError, ReviewRequest
from yoke_contracts.session_control.function_ids import (
    RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
    RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
)
from yoke_contracts.session_control.review_watch import (
    CHECKOUT_MISSING,
    NETWORK_UNREACHABLE,
    READER_CRASHED,
    REVIEW_NETWORK_WAIT_SECONDS,
)
from yoke_harness import session_relay_review_checks as checks

INVENTORY = SimpleNamespace(relay_id="machine:m", machine_id="m", project_ids=(7,))
CHECK = {"project_id": 7, "public_ref": "ALPHA-5", "lease_id": "L",
         "provider": "gh", "number": "12", "source": "ALPHA-5", "target": "main"}
SIGNED_OUT = ReviewHostError("review_host_unreachable", "gh: authentication failed (exit 1)")


def _request() -> ReviewRequest:
    return ReviewRequest(provider="gh", number="12", url="u", source="ALPHA-5",
                         target="main", head_sha="a" * 40, state=OPEN, approved_head=True)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Dispatcher:
    def __init__(self, claim):
        self.claim, self.reports = claim, []

    def __call__(self, *, function_id, target, payload, timeout_s):
        if function_id == RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID:
            return self.claim
        assert function_id == RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID
        self.reports.append(payload)
        return SimpleNamespace(success=True, result={"recorded": len(payload["results"])})


def _run(reads, reachable, *, claim=None, checkouts=None, clock=None):
    clock = clock or Clock()
    answers = iter(reads)

    def read(_root, _provider, _number):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    dispatcher = Dispatcher(claim or SimpleNamespace(success=True, result={"checks": [CHECK]}))
    outcome = checks.check_review_requests(
        dispatcher, INVENTORY, read=read, reachable=reachable, sleep=clock.sleep,
        clock=clock, checkouts=lambda: {7: Path("/repo")} if checkouts is None else checkouts,
        provider_host=lambda _root: "github.com",
    )
    results = dispatcher.reports[0]["results"] if dispatcher.reports else []
    return outcome, results, clock


def test_first_run_after_login_waits_for_the_network_then_reads_the_request():
    # Booted 9 s ago: gh fails as if signed out while github.com is unreachable.
    clock, up_at = Clock(), 30.0
    outcome, [result], _ = _run(
        [SIGNED_OUT, _request()], lambda _host: clock.now >= up_at, clock=clock
    )
    assert outcome["state"] == "reported" and outcome["failed"] == 0
    assert result["request"]["approved_head"] is True and "error_code" not in result
    assert up_at <= clock.now < REVIEW_NETWORK_WAIT_SECONDS


def test_a_network_that_never_comes_up_is_reported_as_that_cause_within_the_bound():
    outcome, [result], clock = _run([SIGNED_OUT], lambda _host: False)
    assert result["error_code"] == NETWORK_UNREACHABLE
    assert "github.com:443 was not reachable" in result["error"]
    assert "authentication failed" in result["error"]
    assert clock.now <= REVIEW_NETWORK_WAIT_SECONDS
    assert outcome["failed"] == 1


def test_a_reachable_host_that_refuses_is_reported_at_once_with_its_own_reason():
    outcome, [result], clock = _run([SIGNED_OUT], lambda _host: True)
    assert result["error_code"] == "review_host_unreachable" and clock.now == 0


def test_no_checkout_of_the_project_names_how_to_add_one():
    _, [result], _ = _run([], lambda _host: True, checkouts={})
    assert result["error_code"] == CHECKOUT_MISSING
    assert "yoke project install" in result["error"]


def test_a_server_without_review_checks_leaves_the_poll_alone():
    refused = SimpleNamespace(
        success=False, error=SimpleNamespace(code="function_version_skew", message="floor")
    )
    outcome, results, _ = _run([], lambda _host: True, claim=refused)
    assert outcome == {"state": "claim_failed", "error_code": "function_version_skew"}
    assert results == []


def test_nothing_due_reports_nothing():
    outcome, results, _ = _run(
        [], lambda _host: True, claim=SimpleNamespace(success=True, result={"checks": []})
    )
    assert outcome == {"state": "none", "checked": 0} and results == []


def test_a_crash_never_breaks_the_relay_poll():
    def explode(**_kwargs):
        raise RuntimeError("boom")

    assert checks.run_review_checks(explode, INVENTORY)["state"] == "failed"


def test_one_crashed_read_is_reported_and_the_others_still_read():
    other = {**CHECK, "public_ref": "ALPHA-6", "lease_id": "M"}
    claim = SimpleNamespace(success=True, result={"checks": [CHECK, other]})
    clock = Clock()
    answers = iter([RuntimeError("boom"), _request()])

    def read(*_):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    dispatcher = Dispatcher(claim)
    outcome = checks.check_review_requests(
        dispatcher, INVENTORY, read=read, reachable=lambda _host: True, sleep=clock.sleep,
        clock=clock, checkouts=lambda: {7: Path("/repo")},
        provider_host=lambda _root: "github.com",
    )
    crashed, good = dispatcher.reports[0]["results"]
    assert outcome["failed"] == 1
    assert (crashed["public_ref"], crashed["lease_id"]) == ("ALPHA-5", "L")
    assert crashed["error_code"] == READER_CRASHED
    assert "RuntimeError: boom" in crashed["error"]
    assert good["public_ref"] == "ALPHA-6" and good["request"]["number"] == "12"


def test_a_claim_reply_the_relay_cannot_read_names_the_field():
    claim = SimpleNamespace(success=True, result={"checks": [{"project_id": 7}]})
    outcome = checks.run_review_checks(Dispatcher(claim), INVENTORY)
    assert outcome["state"] == "failed" and "public_ref" in outcome["error"]
