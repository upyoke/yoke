"""Owner-private file checks select the platform permission model."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from yoke_contracts import owner_private_path


@pytest.mark.posix_only(reason='POSIX mode bits do not model DACLs')
def test_posix_owner_private_file_requires_private_mode(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o600)

    assert owner_private_path.is_owner_private_file(path) is True

    path.chmod(0o640)
    assert owner_private_path.is_owner_private_file(path) is False


@pytest.mark.windows
def test_windows_owner_private_file_uses_dacl_validator(
    monkeypatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    checked: list[Path] = []
    monkeypatch.setattr(owner_private_path, "_WINDOWS_PERMISSIONS", True)
    monkeypatch.setattr(
        owner_private_path.windows_private_directory,
        "is_private_file",
        lambda selected: checked.append(selected) or True,
    )

    assert owner_private_path.is_owner_private_file(path) is True
    assert checked == [path]


@pytest.mark.windows
def test_owner_private_path_exports_only_file_validator() -> None:
    assert {"posix_uid", "is_current_user_owned_path", "is_others_unwritable_directory", "is_others_unwritable_file",
            "is_owner_private_file", "is_owner_private_directory",
            "create_owner_private_directory", "create_owner_private_temporary",
            "keep_owner_private", "write_owner_private"} == set(owner_private_path.__all__)


@pytest.mark.windows
@pytest.mark.parametrize("data", ["héllo", b"secret"])
def test_atomic_private_write(data, tmp_path):
    path = tmp_path / "secret"
    owner_private_path.write_owner_private(path, data)
    assert path.read_bytes() == (data.encode("utf-8") if isinstance(data, str) else data)
    assert owner_private_path.is_owner_private_file(path)
    owner_private_path.write_owner_private(path, b"replacement")
    assert path.read_bytes() == b"replacement"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.windows
def test_private_write_replace_failure_preserves_old_data(monkeypatch, tmp_path):
    path = tmp_path / "secret"
    owner_private_path.write_owner_private(path, b"before")
    def fail(*args):
        raise PermissionError("locked")
    monkeypatch.setattr(owner_private_path.os, "replace", fail)
    with pytest.raises(OSError, match="owner_private_write_failed"):
        owner_private_path.write_owner_private(path, b"after")
    assert path.read_bytes() == b"before"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.windows
def test_private_directory_creation_and_existing_unsafe_refusal(tmp_path):
    path = tmp_path / "private"
    assert owner_private_path.create_owner_private_directory(path) == path
    assert owner_private_path.is_owner_private_directory(path)
    owner_private_path.create_owner_private_directory(path)
    if os.name != "nt":
        path.chmod(0o755)
        with pytest.raises(OSError, match="owner_private_directory_unsafe"):
            owner_private_path.create_owner_private_directory(path)
        assert path.stat().st_mode & 0o777 == 0o755


@pytest.mark.windows
def test_private_write_does_not_create_parents(tmp_path):
    with pytest.raises(OSError):
        owner_private_path.write_owner_private(tmp_path / "missing" / "secret", b"no")
    assert not (tmp_path / "missing").exists()


@pytest.mark.windows
def test_windows_private_creation_explicitly_sets_token_user_owner(monkeypatch, tmp_path):
    """Elevated Windows tokens can otherwise default ownership to Administrators."""
    from types import SimpleNamespace
    windows = owner_private_path.windows_private_directory
    descriptors, masks = [], []
    class Function:
        def __init__(self, callback):
            self.callback = callback
        def __call__(self, *args):
            return self.callback(*args)
    def convert(sddl, revision, output, length):
        descriptors.append(sddl)
        output._obj.value = 123
        return 1
    api = SimpleNamespace(
        ConvertStringSecurityDescriptorToSecurityDescriptorW=Function(convert),
        SetFileSecurityW=Function(lambda path, mask, descriptor: masks.append(mask) or 1),
        CreateDirectoryW=Function(lambda *args: 1),
        LocalFree=Function(lambda *args: None),
    )
    monkeypatch.setattr(windows.ctypes, 'WinDLL', lambda *a, **k: api, raising=False)
    monkeypatch.setattr(windows, '_configure_apis', lambda *args: None)
    monkeypatch.setattr(windows, '_current_user_sid', lambda *args: 'S-1-5-21-123')
    windows.create_private_directory(tmp_path / 'private')
    windows.make_private_file(tmp_path / 'file')
    assert all(sddl.startswith('O:S-1-5-21-123D:P') for sddl in descriptors)
    assert masks[0] & windows._OWNER_SECURITY_INFORMATION


@pytest.mark.windows
@pytest.mark.windows_only(reason='native Windows directory ACL contract')
def test_machine_private_directory_recurses_and_preserves_existing(tmp_path):
    from yoke_contracts.machine_config.directories import create_private_directory
    parent = tmp_path / 'new'
    target = parent / 'nested'
    assert create_private_directory(target) == target
    assert owner_private_path.is_owner_private_directory(parent)
    assert owner_private_path.is_owner_private_directory(target)
    # Existing directories retain their descriptor, even when not owner-private.
    existing = tmp_path / 'existing'
    existing.mkdir()
    before = owner_private_path.is_owner_private_directory(existing)
    assert create_private_directory(existing) == existing
    assert owner_private_path.is_owner_private_directory(existing) == before


@pytest.mark.windows
def test_private_write_retries_windows_sharing_violation(monkeypatch, tmp_path):
    from yoke_contracts import filesystem_safety

    path = tmp_path / 'secret'
    owner_private_path.write_owner_private(path, b'before')
    replace = os.replace
    attempts = []

    def busy(source, target):
        attempts.append(target)
        assert path.read_bytes() == b'before'
        if len(attempts) < 3:
            raise PermissionError(13, 'sharing violation')
        replace(source, target)

    monkeypatch.setattr(filesystem_safety, '_RETRY_SHARING_VIOLATIONS', True)
    monkeypatch.setattr(filesystem_safety.time, 'sleep', lambda delay: None)
    monkeypatch.setattr(os, 'replace', busy)
    owner_private_path.write_owner_private(path, b'after')
    assert path.read_bytes() == b'after'
    assert owner_private_path.is_owner_private_file(path)
    assert len(attempts) == 3
    assert list(tmp_path.iterdir()) == [path]


def test_private_temporary_is_private_before_the_first_write(tmp_path: Path) -> None:
    descriptor, created = owner_private_path.create_owner_private_temporary(
        prefix="log-", suffix=".log", directory=tmp_path,
    )
    try:
        assert created.parent == tmp_path and created.name.endswith(".log")
        assert owner_private_path.is_owner_private_file(created)
        os.write(descriptor, b"evidence\n")
    finally:
        os.close(descriptor)
    assert created.read_bytes() == b"evidence\n"


def test_private_temporary_refusal_removes_the_file(
    monkeypatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(owner_private_path, "is_owner_private_file", lambda path: False)
    with pytest.raises(OSError, match="owner_private_write_denied"):
        owner_private_path.create_owner_private_temporary(
            prefix="log-", suffix=".log", directory=tmp_path,
        )
    assert list(tmp_path.iterdir()) == []


def _rewrite_with_default_permissions(path: Path, content: str) -> None:
    """Replace a file the way Cursor does: a new file, default permissions."""
    replacement = path.with_name(path.name + ".new")
    replacement.write_text(content, encoding="utf-8")
    replacement.chmod(0o644)
    os.replace(replacement, path)


@pytest.mark.posix_only(reason='POSIX mode bits do not model DACLs')
def test_keep_owner_private_restores_a_rewritten_private_file(tmp_path: Path) -> None:
    private = tmp_path / "cli-config.json"
    private.write_text("{}", encoding="utf-8")
    private.chmod(0o600)
    shared = tmp_path / "shared.json"
    shared.write_text("{}", encoding="utf-8")
    shared.chmod(0o644)

    with owner_private_path.keep_owner_private([private, shared, tmp_path / "absent.json"]):
        _rewrite_with_default_permissions(private, '{"written": "by child"}')

    assert owner_private_path.is_owner_private_file(private)
    assert private.read_text(encoding="utf-8") == '{"written": "by child"}'
    assert not owner_private_path.is_owner_private_file(shared)


@pytest.mark.posix_only(reason='POSIX mode bits do not model DACLs')
def test_keep_owner_private_names_a_failed_restore(monkeypatch, tmp_path: Path) -> None:
    private = tmp_path / "cli-config.json"
    private.write_text("{}", encoding="utf-8")
    private.chmod(0o600)

    def refuse(*_args, **_kwargs):
        raise PermissionError("denied")

    with pytest.raises(OSError, match="owner_private_restore_failed: .*cli-config.json"):
        with owner_private_path.keep_owner_private([private]):
            _rewrite_with_default_permissions(private, "{}")
            monkeypatch.setattr(os, "chmod", refuse)


@pytest.mark.windows
def test_windows_keep_owner_private_restores_the_dacl(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "cli-config.json"
    path.write_text("{}", encoding="utf-8")
    state = {"private": True}
    monkeypatch.setattr(owner_private_path, "_WINDOWS_PERMISSIONS", True)
    monkeypatch.setattr(owner_private_path.windows_private_directory, "is_private_file",
                        lambda selected: state["private"])
    monkeypatch.setattr(owner_private_path.windows_private_directory, "make_private_file",
                        lambda selected: state.update(private=True))

    with owner_private_path.keep_owner_private([path]):
        state["private"] = False

    assert state["private"] is True
