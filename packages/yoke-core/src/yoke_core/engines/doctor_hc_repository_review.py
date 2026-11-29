"""Doctor health check: can this checkout open and land reviews?

A landing the branch policy (or ``always_send_to_review``) sends to review
opens its pull or merge request with the sign-in the repository selects:
the Yoke GitHub App, the developer's ``gh``, or the developer's ``glab``.
PASS names that sign-in; WARN names what is missing — the tool, its
sign-in, or read access to the project — and the command that fixes it.
The facts are the ones ``yoke status`` prints for the same checkout.
"""

from __future__ import annotations

from yoke_contracts.runtime_ports.credentialed_git import get_credentialed_git

from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector, _resolve_repo_root

CHECK_ID = "repository-review-access"
CHECK_NAME = "Repository review access"


def hc_repository_review_access(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    del conn, args
    root = _resolve_repo_root()
    if not root:
        rec.record(CHECK_ID, CHECK_NAME, "SKIP", "not inside a git checkout")
        return
    facts = get_credentialed_git().review_access(root)
    if not facts.get("remote"):
        rec.record(CHECK_ID, CHECK_NAME, "SKIP", "this checkout has no remote; it lands locally")
        return
    tool = str(facts.get("tool") or "")
    tool_facts = facts.get(tool) or {}
    detail = (
        f"{facts['remote']}: {tool} installed={bool(tool_facts.get('installed'))} "
        f"signed_in={bool(tool_facts.get('signed_in'))} "
        f"can_read_project={bool(tool_facts.get('can_read'))}"
    )
    if facts.get("sign_in") in ("yoke-app", tool):
        rec.record(CHECK_ID, CHECK_NAME, "PASS", f"reviews open through {facts['sign_in']}; {detail}")
        return
    issue = (facts.get("issues") or [{}])[0]
    rec.record(
        CHECK_ID, CHECK_NAME, "WARN",
        f"{issue.get('message') or 'no review sign-in reaches origin'}; {detail}. "
        f"Fix: {issue.get('hint') or f'sign in with {tool}'}",
    )


__all__ = ["hc_repository_review_access"]
