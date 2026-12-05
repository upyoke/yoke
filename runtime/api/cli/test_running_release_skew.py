"""Direction-aware comparison of the running code with a reference release."""

from __future__ import annotations

from yoke_cli import running_release_skew as drift
from yoke_cli.transport import source_build_skew


def test_packaged_launch_numbers_establish_both_directions() -> None:
    ahead = drift.compare_running_to_release(
        "0.1.1+launch.245",
        running_version="0.1.1+launch.246",
        running_module_file="",
    )
    behind = drift.compare_running_to_release(
        "0.1.1+launch.246",
        running_version="0.1.1+launch.245",
        running_module_file="",
    )

    assert ahead.relationship == drift.RUNNING_AHEAD
    assert behind.relationship == drift.RUNNING_BEHIND


def test_source_checkout_uses_git_relationship(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(drift, "source_checkout_root", lambda module: tmp_path)
    monkeypatch.setattr(
        source_build_skew,
        "compare_to_server_build",
        lambda root, build: source_build_skew.BuildComparison(
            source_build_skew.AHEAD,
            local_head="abc",
            server_build=build,
            ahead_by=1,
        ),
    )

    comparison = drift.compare_running_to_release(
        "0.1.1+launch.245",
        running_version="",
        running_module_file="/checkout/yoke_cli/__init__.py",
    )

    assert comparison.relationship == drift.RUNNING_AHEAD
    assert comparison.source_checkout == str(tmp_path)


def test_unknown_release_fails_open() -> None:
    comparison = drift.compare_running_to_release(
        "source-deadbeef",
        running_version="source-cafebabe",
        running_module_file="",
    )
    fallback = drift.compare_running_to_release(
        "0.1.0",
        running_version="0.1.1+launch.246",
        running_module_file="",
    )

    assert comparison.relationship == drift.RUNNING_UNKNOWN
    assert fallback.relationship == drift.RUNNING_UNKNOWN
