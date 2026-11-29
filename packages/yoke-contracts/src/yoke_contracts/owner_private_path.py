"""Cross-platform owner-private local path validation and atomic writes."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import tempfile
from typing import Iterable, Iterator

if __package__:
    from yoke_contracts import windows_private_directory, windows_others_unwritable_directory
    from yoke_contracts.filesystem_safety import retry_sharing_violations
else:
    import _yoke_windows_private_directory as windows_private_directory
    import _yoke_windows_others_unwritable_directory as windows_others_unwritable_directory
    from _yoke_filesystem_safety import retry_sharing_violations

_WINDOWS_PERMISSIONS = os.name == "nt"


def posix_uid() -> int:
    """Return the local POSIX uid; native Windows has no POSIX identity."""
    if os.name == "nt":
        raise OSError("platform_unsupported: POSIX uid unavailable on Windows; use the native Windows owner predicate")
    return os.getuid()


def _is_private(path: str | Path, *, directory: bool) -> bool:
    selected = Path(path)
    try:
        info = selected.stat(follow_symlinks=False)
        if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
            return False
        if _WINDOWS_PERMISSIONS:
            check = (windows_private_directory.is_private_directory if directory
                     else windows_private_directory.is_private_file)
            return check(selected)
        if info.st_uid != os.getuid():
            return False
        return not bool(stat.S_IMODE(info.st_mode) & 0o077)
    except OSError:
        return False


def is_owner_private_file(path: str | Path) -> bool:
    """Return whether a regular file is accessible only to trusted principals."""
    return _is_private(path, directory=False)


def is_owner_private_directory(path: str | Path) -> bool:
    """Validate directory ownership and private mode or protected Windows DACL."""
    return _is_private(path, directory=True)


def is_current_user_owned_path(path: str | Path) -> bool:
    """Check ownership without requiring private access to the path."""
    selected = Path(path)
    try:
        if _WINDOWS_PERMISSIONS:
            return windows_others_unwritable_directory.is_current_user_owned_path(selected)
        return selected.lstat().st_uid == os.getuid()
    except OSError:
        return False


def is_others_unwritable_directory(path: str | Path) -> bool:
    """Allow shared reads, requiring owner identity and no other-user writes."""
    selected = Path(path)
    try:
        info = selected.lstat()
        if not stat.S_ISDIR(info.st_mode):
            return False
        if _WINDOWS_PERMISSIONS:
            return windows_others_unwritable_directory.is_others_unwritable_directory(selected)
        return info.st_uid == os.getuid() and not stat.S_IMODE(info.st_mode) & 0o022
    except OSError:
        return False


def is_others_unwritable_file(path: str | Path) -> bool:
    """Check file write grants, permitting readable/system-owned executables.

    POSIX uses regular-file mode bits; Windows requires a trusted owner and
    no effective write grant outside the account, SYSTEM and Administrators.
    Symlinks refuse; callers checking an interpreter resolve its target first.
    """
    selected = Path(path)
    try:
        info = selected.lstat()
        if not stat.S_ISREG(info.st_mode):
            return False
        if _WINDOWS_PERMISSIONS:
            return windows_others_unwritable_directory.is_others_unwritable_file(selected)
        return not bool(stat.S_IMODE(info.st_mode) & 0o022)
    except OSError:
        return False


def create_owner_private_directory(path: str | Path) -> Path:
    """Create one private directory; refuse unsafe existing paths, create no parents."""
    selected = Path(path)
    try:
        if _WINDOWS_PERMISSIONS:
            windows_private_directory.create_private_directory(selected)
        else:
            selected.mkdir(mode=0o700)
    except FileExistsError:
        pass
    if not is_owner_private_directory(selected):
        raise OSError(f"owner_private_directory_unsafe: {selected}; repair ownership/access before retrying")
    return selected


def write_owner_private(path: str | Path, data: str | bytes) -> None:
    """Atomically replace a private file, without creating parents.

    Text is UTF-8. The same-directory temporary file is made private before any
    data is written, flushed and fsynced before replacement. Errors are OSError.
    """
    selected = Path(path)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    descriptor, temporary = tempfile.mkstemp(prefix=f".{selected.name}.", dir=selected.parent)
    temporary = Path(temporary)
    try:
        if _WINDOWS_PERMISSIONS:
            windows_private_directory.make_private_file(temporary)
        else:
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            descriptor = -1
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        if not is_owner_private_file(temporary):
            raise OSError(f"owner_private_write_denied: {selected}; repair owner permissions and retry")
        retry_sharing_violations(lambda: os.replace(temporary, selected))
    except OSError as exc:
        raise OSError(f"owner_private_write_failed: {selected}; check parent access and close open destination handles: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)


@contextmanager
def keep_owner_private(paths: Iterable[str | Path]) -> Iterator[None]:
    """Keep files that are owner-private now owner-private after the block.

    For a child process that replaces its own private file with default
    permissions on every run. Permissions are restored in place, so the
    content the child wrote is kept. A file that was not private stays as it
    was; one that cannot be made private again raises a named OSError.
    """
    private = [Path(path) for path in paths if is_owner_private_file(path)]
    try:
        yield
    finally:
        for selected in private:
            if not selected.is_file() or selected.is_symlink() or is_owner_private_file(selected):
                continue
            try:
                if _WINDOWS_PERMISSIONS:
                    windows_private_directory.make_private_file(selected)
                else:
                    os.chmod(selected, 0o600)
            except OSError as exc:
                raise OSError(f"owner_private_restore_failed: {selected} lost its owner-only permissions and could not be made private again ({exc}); restrict it to your account, then rerun") from exc
            if not is_owner_private_file(selected):
                raise OSError(f"owner_private_restore_failed: {selected} lost its owner-only permissions and is still readable by others; restrict it to your account, then rerun")


def create_owner_private_temporary(
    *, prefix: str, suffix: str, directory: str | Path | None = None,
) -> tuple[int, Path]:
    """Create a new private temporary file; return its open descriptor and path.

    The file is private before the caller writes anything, for streams such as
    retained logs that cannot be written in one atomic replace.
    """
    descriptor, raw = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
    created = Path(raw)
    try:
        if _WINDOWS_PERMISSIONS:
            windows_private_directory.make_private_file(created)
        else:
            os.fchmod(descriptor, 0o600)
        if not is_owner_private_file(created):
            raise OSError(f"owner_private_write_denied: {created}; repair owner permissions and retry")
    except BaseException:
        os.close(descriptor)
        created.unlink(missing_ok=True)
        raise
    return descriptor, created


__all__ = ["posix_uid", "is_current_user_owned_path", "is_others_unwritable_directory", "is_others_unwritable_file",
           "is_owner_private_file", "is_owner_private_directory",
           "create_owner_private_directory", "create_owner_private_temporary",
           "keep_owner_private", "write_owner_private"]
