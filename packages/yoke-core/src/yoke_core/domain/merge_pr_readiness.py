"""Draft readiness at the read-only check boundary: a draft waits for its person."""

from yoke_core.domain.merge_context import MergeArgs, MergeContext
from yoke_core.domain.merge_github_discovery import find_existing_pr
from yoke_core.domain.merge_github_queue import read_pr_landing_state


def check_standalone_draft(readiness, *, item) -> None:
    ctx = MergeContext(
        args=MergeArgs(branch=readiness.branch, target=readiness.target),
        repo_root=str(readiness.repo_root),
        project=str((item.get("project") or {}).get("slug") or ""),
    )
    _url, pr_num = find_existing_pr(ctx)
    if pr_num:
        state, error = read_pr_landing_state(ctx, pr_num)
        if error:
            readiness.merge_will.append(f"recheck pull request {pr_num}: {error}")
        elif state is not None and state.draft:
            readiness.merge_will.append(
                f"wait: PR {pr_num} is a draft; mark it ready for review on GitHub"
            )
