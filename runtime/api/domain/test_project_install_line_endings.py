"""Yoke-managed files stay stable when Git converts their line endings."""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_cli.project_install.contract_files import (
    apply_contract_files,
    reconcile_gitignore,
)
from yoke_cli.project_install.files import sha256_text

pytestmark = pytest.mark.windows

CONTENT = "# Settings\n\nline one\nline two\n"


def _crlf(text: str) -> bytes:
    return text.replace("\n", "\r\n").encode("utf-8")


def test_digest_ignores_crlf_conversion() -> None:
    assert sha256_text(CONTENT) == sha256_text(CONTENT.replace("\n", "\r\n"))
    assert sha256_text(CONTENT) != sha256_text(CONTENT + "x")


def test_crlf_seeded_contract_file_is_adopted(tmp_path: Path) -> None:
    target = tmp_path / ".yoke" / "project.config"
    target.parent.mkdir()
    target.write_bytes(_crlf(CONTENT))

    contract, written, existing, adopted = apply_contract_files(
        tmp_path, [{"path": ".yoke/project.config", "content": CONTENT}], {}
    )

    assert adopted == [".yoke/project.config"]
    assert contract == {".yoke/project.config": sha256_text(CONTENT)}
    assert written == []


def test_gitignore_backfill_keeps_crlf(tmp_path: Path) -> None:
    target = tmp_path / ".yoke" / ".gitignore"
    target.parent.mkdir()
    target.write_bytes(b"local/\r\n")

    missing = reconcile_gitignore(
        tmp_path, [{"path": ".yoke/.gitignore", "content": "local/\nstrategy/\n"}]
    )

    assert missing == ["strategy/"]
    assert target.read_bytes() == b"local/\r\nstrategy/\r\n"
