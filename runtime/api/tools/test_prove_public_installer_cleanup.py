"""The installer proof reports its first failure by name and its cleanup can never mask it."""

from __future__ import annotations

import os
from pathlib import Path
import stat

import pytest

from runtime.api.tools import prove_public_installer as proof


def test_cleanup_removes_read_only_files_through_the_extended_length_path(monkeypatch, tmp_path):
    root = tmp_path / "yip-root"
    (root / "deep").mkdir(parents=True)
    locked = root / "deep" / "lease"
    locked.write_text("x", encoding="utf-8")
    os.chmod(locked, stat.S_IREAD)
    seen = []
    real = proof.platform_fs.extended_length_path
    monkeypatch.setattr(proof.platform_fs, "extended_length_path", lambda path: seen.append(path) or real(path))

    proof.remove_proof_tree(root)

    assert seen == [root]
    assert not root.exists()


def test_cleanup_failure_is_reported_not_raised(monkeypatch, tmp_path, capsys):
    def refuse(*_args, **_kwargs):
        raise OSError(145, "The directory is not empty")

    monkeypatch.setattr(proof.shutil, "rmtree", refuse)

    proof.remove_proof_tree(tmp_path)

    err = capsys.readouterr().err
    assert err.startswith(f"installer_proof_cleanup_incomplete: {tmp_path}: ")
    assert "delete that folder by hand" in err


@pytest.mark.parametrize("error", [RuntimeError("installer_ci_failed: install.ps1 exited 1"), AssertionError("x")])
def test_main_names_the_first_failure_and_still_cleans_up(monkeypatch, tmp_path, capsys, error):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    removed = []

    def fail(root):
        raise error

    monkeypatch.setattr(proof, "prove", fail)
    monkeypatch.setattr(proof, "remove_proof_tree", removed.append)

    assert proof.main() == 1

    err = capsys.readouterr().err
    assert err.splitlines()[0] == f"installer_proof_failed: {type(error).__name__}: {error}"
    assert "Traceback" not in err
    assert len(removed) == 1 and Path(removed[0]).name.startswith("yip-")


def test_deepest_path_length_counts_the_full_file_path(tmp_path):
    (tmp_path / "a" / "bb").mkdir(parents=True)
    target = tmp_path / "a" / "bb" / "ccc.txt"
    target.write_text("x", encoding="utf-8")
    assert proof.deepest_path_length(tmp_path) == len(os.path.abspath(target))
