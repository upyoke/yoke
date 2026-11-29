"""One resolver per repository picks direct push or review, remembering nothing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from yoke_cli.config import repository_branch_policy as policy
from yoke_core.domain import merge_delivery_route as route

NOT_FOUND = policy._NOT_FOUND


def _reader(answers):
    def get(path):
        for suffix, answer in answers.items():
            if path.endswith(suffix):
                return answer
        raise AssertionError(f"unexpected read {path}")

    return get


@pytest.mark.parametrize(
    "rules,branch,expected",
    [
        ([{"type": "pull_request"}, {"type": "required_status_checks"}], {"protected": True}, policy.REVIEW),
        ([], {"protected": True}, policy.REVIEW),
        ([{"type": "required_status_checks"}], {"protected": True}, policy.DIRECT),
        (NOT_FOUND, {"protected": False}, policy.DIRECT),
    ],
)
def test_github_policy_reads_rulesets_then_the_protected_bit(rules, branch, expected):
    get = _reader({"rules/branches/main": rules, "branches/main": branch})
    assert policy.github_route(get, "acme/widgets", "main")[0] == expected


@pytest.mark.parametrize(
    "answer,expected",
    [
        (NOT_FOUND, policy.DIRECT),
        ({"push_access_levels": [{"access_level": 0}]}, policy.REVIEW),
        ({"push_access_levels": [{"access_level": 40}]}, policy.DIRECT),
    ],
)
def test_gitlab_policy_reads_protected_branches(answer, expected):
    get = _reader({"protected_branches/main": answer})
    assert policy.gitlab_route(get, "acme/group/widgets", "main")[0] == expected


def _checkout(tmp_path: Path, remote: str | None) -> Path:
    root = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(root), "remote", "add", "origin", remote], check=True)
    return root


def test_no_remote_is_direct_and_no_sign_in_is_unreadable(tmp_path, monkeypatch):
    assert policy.read(str(_checkout(tmp_path, None)), "main")["route"] == policy.DIRECT
    monkeypatch.setattr("yoke_cli.config.credentialed_git.configured_web_url", lambda: "https://github.com")
    monkeypatch.setattr("yoke_cli.config.credentialed_git.stored_app_token", lambda *_a: "")
    other = tmp_path / "other"
    other.mkdir()
    read = policy.read(str(_checkout(other, "https://github.com/acme/widgets.git")), "main")
    assert read["route"] == policy.UNREADABLE
    assert "gh is not signed in to github.com" in read["reason"]


@pytest.fixture
def answer(monkeypatch):
    holder = {"value": {"route": "unreadable", "reason": "nobody can read it", "sign_in": "own"}}

    class Port:
        @staticmethod
        def branch_policy(_root, _target):
            return holder["value"]

    monkeypatch.setattr(route, "get_credentialed_git", lambda: Port)
    return holder


def _resolve(root, *, per_item_review=False):
    return route.resolve(str(root), "main", per_item_review=per_item_review, resume_command="yoke merge item X-1")


def _config(root: Path, text: str) -> None:
    (root / ".yoke").mkdir(exist_ok=True)
    (root / ".yoke" / "project.config").write_text(text)


def test_an_unreadable_policy_tries_the_direct_push(tmp_path, answer):
    chosen = _resolve(tmp_path)
    assert not chosen.review and not chosen.refusal
    assert "nobody can read it" in chosen.reason


def test_review_comes_from_pr_setting_or_policy(tmp_path, answer):
    answer["value"] = {"route": "direct", "reason": "open", "sign_in": "yoke-app"}
    assert _resolve(tmp_path, per_item_review=True).review
    _config(tmp_path, "always_send_to_review=true\n")
    chosen = _resolve(tmp_path)
    assert chosen.review and not chosen.refusal and "always_send_to_review" in chosen.reason
    _config(tmp_path, "always_send_to_review=false\n")
    answer["value"] = {"route": "review", "reason": "a ruleset on main requires a pull request", "sign_in": "gh"}
    chosen = _resolve(tmp_path)
    assert chosen.review and not chosen.refusal and "through gh" in chosen.reason


@pytest.mark.parametrize("sign_in", ["yoke-app", "gh", "glab"])
def test_every_review_sign_in_opens_the_review(tmp_path, answer, sign_in):
    answer["value"] = {"route": "review", "reason": "protected", "sign_in": sign_in}
    chosen = _resolve(tmp_path)
    assert chosen.review and not chosen.refusal


def test_review_with_no_provider_refuses_and_changes_nothing(tmp_path, answer):
    answer["value"] = {"route": "review", "reason": "protected", "sign_in": "own"}
    refused = _resolve(tmp_path)
    assert refused.review and refused.refusal.startswith("review_route_unavailable:")
    for option in ("Install `gh`", "`glab`", "merge it on the host yourself",
                   "yoke merge item X-1", "Nothing changed"):
        assert option in refused.refusal


def test_a_malformed_setting_refuses_by_name(tmp_path, answer):
    _config(tmp_path, "always_send_to_review=sometimes\n")
    refused = _resolve(tmp_path)
    assert refused.refusal.startswith("project_config_invalid:")
    assert "always_send_to_review" in refused.refusal
