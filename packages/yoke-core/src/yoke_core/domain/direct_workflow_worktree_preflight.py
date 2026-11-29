"""Engine-owned worktree preparation for Dash and Blitz execution."""

from __future__ import annotations

from yoke_core.domain.public_item_target import public_item_target

import argparse
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
import sys
from typing import Iterator, List, Optional

from yoke_contracts.conflict_survey import (
    DURABLE_PENDING,
    INCOMPLETE_DURABLE_STATES,
)
from yoke_core.domain.path_claims_overlap_survey import (
    SURVEY_ADVISORY_PROCEED,
    SURVEY_ADVISORY_YIELD,
)
from yoke_contracts.item_worktrees import runs_without_git_lane
from yoke_core.domain.worktree_prepare_orientation import lane_orientation
from yoke_core.domain.worktree_preflight_outcome import (
    unexpected_failure_envelope,
)
from yoke_core.domain.worktree_preflight import run_preflight
from yoke_core.domain.source_pythonpath import (
    PYTEST_RUN_RECIPE,
    SOURCE_RUN_RECIPE,
    is_yoke_shaped_tree,
)


@contextmanager
def _session_identity(session_id: str) -> Iterator[None]:
    previous = os.environ.get("YOKE_SESSION_ID")
    if session_id:
        os.environ["YOKE_SESSION_ID"] = session_id
    try:
        yield
    finally:
        if session_id:
            if previous is None:
                os.environ.pop("YOKE_SESSION_ID", None)
            else:
                os.environ["YOKE_SESSION_ID"] = previous


def _prepare_dash_path_claim(
    *,
    item_id: int,
    touch_paths: tuple[str, ...],
    integration_target: str,
) -> Optional[str]:
    """Validate already-registered selected-Dash path-claim coverage.

    Routes the work-claim-holder read and the coverage check through the
    transport-aware dispatcher so an https-connected session relays them
    to the control plane. The holder read (``claims.work.holder_get``)
    preserves the "no live item work claim" refusal;
    ``claims.path.survey_ensure`` confirms coverage without registering
    or widening. Returns an error string to block preparation, or
    ``None`` on success / no-op.
    """
    from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
    call_dispatcher = get_structured_dispatch().call_dispatcher

    target = public_item_target(item_id)
    holder = call_dispatcher(
        function_id="claims.work.holder_get",
        target=target,
    )
    if not holder.success:
        err = holder.error
        return (
            f"{err.code}: {err.message}"
            if err is not None
            else "work-claim holder lookup failed"
        )
    holder_row = (holder.result or {}).get("holder")
    if not holder_row or not holder_row.get("session_id"):
        return "Dash path-claim preparation has no live item work claim"

    ensured = call_dispatcher(
        function_id="claims.path.survey_ensure",
        target=target,
        payload={
            "touch_paths": list(touch_paths),
            "integration_target": integration_target,
        },
    )
    if not ensured.success:
        err = ensured.error
        return err.message if err is not None else "Dash path-claim preparation failed"
    return None


def _run_recipes(worktree_path: str) -> dict[str, str]:
    recipes = {"pytest": PYTEST_RUN_RECIPE}
    if worktree_path and is_yoke_shaped_tree(Path(worktree_path)):
        recipes["source"] = SOURCE_RUN_RECIPE
    return recipes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yoke direct-workflow worktree prepare",
    )
    parser.add_argument("item", help="Item to prepare a lane for, as PREFIX-N.")
    parser.add_argument(
        "--workflow",
        choices=("dash", "blitz"),
        required=True,
        help="Direct workflow the item runs under.",
    )
    parser.add_argument("--project", help="Project that owns the item.")
    parser.add_argument(
        "--session-id",
        default=os.environ.get("YOKE_SESSION_ID", ""),
        help="Session id; default: YOKE_SESSION_ID.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the stable worktree-preparation JSON envelope.",
    )
    return parser


def run(args: List[str]) -> int:
    """Validate the recorded survey, then prepare the ordinary item lane.

    A recorded no-changes survey skips git-lane creation; re-survey with
    paths before any later edit. That skip is not ``worktrees=none``.

    Every path out of here prints exactly one JSON envelope last, success
    or refusal, including an unexpected failure inside preparation.
    """
    parser = _parser()
    parsed = parser.parse_args(args)
    try:
        return _prepare(parser, parsed)
    except Exception as exc:  # noqa: BLE001 — a receipt is owed either way
        print(
            json.dumps(
                unexpected_failure_envelope(str(parsed.item), exc),
                indent=2,
                sort_keys=True,
            )
        )
        return 1


def _prepare(parser: argparse.ArgumentParser, parsed: argparse.Namespace) -> int:
    """Run the preparation the caller asked for, returning its exit status."""
    # Route control-plane reads through the transport-aware dispatcher so an
    # https-connected session relays them to the server instead of opening a
    # local Postgres connection (which the https transport refuses). Item-ref
    # resolution happens server-side from the ``public_ref`` target; the
    # recorded-survey read and conflict re-check run server-side too.
    from yoke_contracts.api.function_call import TargetRef
    from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
    call_dispatcher = get_structured_dispatch().call_dispatcher

    detail = call_dispatcher(
        function_id="items.detail.get",
        target=TargetRef(
            kind="item",
            public_ref=str(parsed.item),
            project_id=parsed.project,
        ),
    )
    if not detail.success:
        message = (
            detail.error.message
            if detail.error is not None
            else "item ref resolution failed"
        )
        parser.error(f"could not resolve item {parsed.item!r}: {message}")
    item = (detail.result or {}).get("item") or {}
    item_id = str(item["public_ref"])
    workflow_id = str((item.get("workflow") or {}).get("id") or "missing")
    if workflow_id != parsed.workflow:
        parser.error(f"item uses workflow {workflow_id!r}, not {parsed.workflow!r}")
    if runs_without_git_lane(item.get("workflow") or {}):
        parser.error(
            f"workflow {workflow_id!r} declares worktrees=none, so this item "
            "has no lane to prepare. Run the work in place under the session's "
            "existing write authority and close out on the evidence."
        )

    status = call_dispatcher(
        function_id="direct_workflow.conflict_survey.status",
        target=public_item_target(item_id),
    )
    if not status.success:
        message = (
            status.error.message
            if status.error is not None
            else "conflict survey status failed"
        )
        parser.error(f"conflict survey status unavailable: {message}")
    survey = status.result or {}
    durable_state = str(survey.get("durable_state") or "")
    if durable_state in INCOMPLETE_DURABLE_STATES:
        print(
            json.dumps(
                {
                    "ok": False,
                    "block_kind": f"conflict-survey-{durable_state}",
                    "narrative": (
                        "Wait for the survey write to finish."
                        if durable_state == DURABLE_PENDING
                        else "Record a new survey because the durable row is unreadable."
                    ),
                    "public_ref": item_id,
                }
            )
        )
        return 1
    if not survey.get("found"):
        print(
            json.dumps(
                {
                    "ok": False,
                    "block_kind": "conflict-survey-missing",
                    "narrative": (
                        "Record the inferred touch set before worktree preparation: "
                        f"yoke direct-workflow {parsed.workflow} survey {item_id} "
                        "--path PATH"
                    ),
                    "public_ref": item_id,
                }
            )
        )
        return 1
    blockers = list(survey.get("blockers") or [])
    advisory_by_contact: dict[tuple[str, str], dict] = {}
    for blocker in blockers:
        owner_public_ref = str(blocker["owner_public_ref"])
        kind = str(blocker.get("kind") or "unknown")
        advisory = advisory_by_contact.setdefault(
            (owner_public_ref, kind),
            {
                "kind": kind,
                "public_ref": str(blocker.get("owner_public_ref") or ""),
                "status": str(blocker.get("state") or "unknown"),
                "shared_paths": [],
                "routes": {
                    "proceed": SURVEY_ADVISORY_PROCEED,
                    "yield": SURVEY_ADVISORY_YIELD,
                },
            },
        )
        path = str(blocker.get("path") or "")
        if path and path not in advisory["shared_paths"]:
            advisory["shared_paths"].append(path)
    for (owner_public_ref, _kind), advisory in advisory_by_contact.items():
        other_detail = call_dispatcher(
            function_id="items.detail.get",
            target=public_item_target(owner_public_ref),
        )
        other_item = (
            (other_detail.result or {}).get("item") if other_detail.success else {}
        )
        advisory["public_ref"] = str(
            other_item.get("public_ref") or advisory["public_ref"]
        )
        if other_item.get("status"):
            advisory["status"] = str(other_item["status"])
        advisory["shared_paths"].sort()
    advisories = list(advisory_by_contact.values())
    touch_paths = tuple(survey.get("touch_paths") or ())
    integration_target = str(survey.get("integration_target") or "main")

    skip_lane = survey.get("no_changes") is True
    with _session_identity(parsed.session_id):
        claim_preparer = None
        if parsed.workflow == "dash" and not skip_lane:
            claim_preparer = partial(
                _prepare_dash_path_claim,
                item_id=item_id,
                touch_paths=touch_paths,
                integration_target=integration_target,
            )
        outcome = run_preflight(
            item_id=item_id,
            project=parsed.project,
            session_id=parsed.session_id,
            actual_cwd=os.getcwd(),
            no_worktree=skip_lane,
            prepare_path_claims=claim_preparer,
        )
        if skip_lane and outcome.ok:
            outcome.notes.append(
                "Recorded no-change survey; skipped git lane. Re-survey "
                "with paths, then re-run prepare, before any edit."
            )
    envelope = outcome.to_envelope()
    if outcome.ok:
        worktree_path = str(envelope.get("worktree_path") or "")
        envelope["run_recipes"] = _run_recipes(worktree_path)
        envelope["lane_orientation"] = lane_orientation(
            item_id,
            worktree_path or os.getcwd(),
            str((item.get("project") or {}).get("id") or ""),
        )
    if advisories:
        envelope["advisories"] = advisories
    from yoke_core.domain.post_deploy_qa_obligation import obligation_from_detail

    post_deploy = obligation_from_detail(item)
    if post_deploy is not None and post_deploy.unanswered:
        envelope["post_deploy_qa"] = post_deploy.as_payload()
    print(json.dumps(envelope, indent=2, sort_keys=True))
    return 0 if outcome.ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


__all__ = ["main", "run"]


if __name__ == "__main__":  # pragma: no cover - module adapter
    raise SystemExit(main())
