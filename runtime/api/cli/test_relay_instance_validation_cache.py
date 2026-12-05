"""Relay resolution reuses a config's validation only while the config is unchanged."""

import json

import pytest

from yoke_contracts.machine_config import relay_instance, schema


def _write(path, payload) -> None:
    path.write_text(json.dumps(payload))


def test_validation_runs_once_per_config_and_a_new_error_still_refuses(
    tmp_path, monkeypatch
):
    config = tmp_path / "config.json"
    payload = schema.canonical_example_payload()
    _write(config, payload)
    calls = []
    real = schema.validate_payload
    monkeypatch.setattr(
        schema, "validate_payload", lambda *a, **k: calls.append(1) or real(*a, **k)
    )

    for _ in range(3):
        relay_instance.resolve_relay_instance(config_path=config, yoke_home=tmp_path)
    assert len(calls) == 1

    payload["disabled_folders"] = ["relative/folder"]
    _write(config, payload)
    with pytest.raises(relay_instance.RelayInstanceError, match="disabled_folders"):
        relay_instance.resolve_relay_instance(config_path=config, yoke_home=tmp_path)
    assert len(calls) == 2
