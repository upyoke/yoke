"""Launch create refuses a reserved qa-walk: key that can never grant walk access."""

from __future__ import annotations

import shlex

import pytest

from runtime.api.domain.session_launch_level_create_test_support import (
    _level_request,
    _two_options,
)
from runtime.api.domain.session_launch_test_support import NOW, authorization
from yoke_core.domain.qa_partition_launch_recipe import partition_launch_command
from yoke_core.domain.qa_walk_launch_key import ITEM_WALK_KEY
from yoke_core.domain.session_launch_requests import create_launch
from yoke_core.domain.session_launch_types import SessionLaunchError
from yoke_core.domain.session_launch_validation import validate_launch_request

PART = "0c943ca68109d5b59e4465666ded0b1972dc7b17949f3c4d570da7c044ca559e"


def _emitted_key(**kwargs) -> str:
    args = shlex.split(partition_launch_command(project="yoke", **kwargs))
    return args[args.index("--idempotency-key") + 1]


def _validate(key: str):
    return validate_launch_request(_level_request(key), max_body_bytes=4096)


@pytest.mark.parametrize(
    "key",
    [
        _emitted_key(subject="YOK-5701", leg="item-qa", key=PART),
        _emitted_key(subject="YOK-5701", leg="reviewing-implementation", key=PART, attempt="12"),
        _emitted_key(subject="run-20261128-030:item-qa:smoke", leg="-", key=PART),
        _emitted_key(subject="smoke@abc123", leg="-", key=PART, attempt="2"),
        "level-key",
        "dash-YOK-5800-1",
        "qa-walk-result:YOK-5701",
        "qa-walk-ended:launch",
    ],
)
def test_sanctioned_walk_shapes_and_ordinary_keys_are_accepted(key: str) -> None:
    assert _validate(key).idempotency_key == key


def test_the_item_walk_shape_is_the_one_authority_parses() -> None:
    key = _emitted_key(subject="YOK-5701", leg="item-qa", key=PART, attempt="3")
    assert ITEM_WALK_KEY.fullmatch(key).groups() == ("YOK-5701", "item-qa", PART, "3")


@pytest.mark.parametrize(
    "key",
    [
        "qa-walk:YOK-5701:run-20261128-030:stopped-host-set-turn:1150",
        "qa-walk:YOK-5701:item-qa:KEY:1",
        f"qa-walk:YOK-5701:item-qa:{PART}:0",
        f"qa-walk:YOK-5701:item-qa:{PART}:ATTEMPT",
        f"qa-walk:YOK-5701:item-qa:{PART.upper()}:1",
        f"qa-walk:YOK-5701:item-qa:{PART}",
        f"qa-walk:run:item-qa:smoke:item-qa:{PART}:1",
        "qa-walk:own",
        "qa-walk:",
    ],
)
def test_malformed_reserved_walk_keys_are_refused_with_the_recipe(key: str) -> None:
    with pytest.raises(SessionLaunchError) as refused:
        _validate(key)
    assert refused.value.code == "qa_walk_key_invalid"
    message = str(refused.value)
    assert repr(key) in message
    assert "yoke qa plan partitions" in message
    assert "verification/walking#launch-a-walker" in message


def test_create_refuses_before_any_launch_is_stored() -> None:
    conn = _two_options(claude=20.0, codex=40.0)
    key = "qa-walk:YOK-5701:run-20261128-030:stopped-host-set-turn:1150"

    with pytest.raises(SessionLaunchError, match="qa_walk_key_invalid|reserved qa-walk"):
        create_launch(conn, auth=authorization(), request=_level_request(key), now=NOW)

    assert conn.execute(
        "SELECT COUNT(*) FROM session_launches WHERE idempotency_key = ?", (key,)
    ).fetchone()[0] == 0
