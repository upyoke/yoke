"""An installed wheel reports the commit its scm_version.json recorded."""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_contracts import install_binding
from yoke_contracts.execution_provenance import collect_execution_provenance
from yoke_contracts.runtime_identity import build_runtime_identity

COMMIT = "e2ec8be23286fbc918a6375dc2717c3d612dc87c"


class _Distribution:
    def __init__(self, root: Path, files: tuple[Path, ...], scm_version: str) -> None:
        self._root = root
        self.version = "7.8.9"
        self.files = files
        self._scm_version = scm_version

    def locate_file(self, path: str | Path) -> Path:
        return self._root / path

    def read_metadata(self, filename: str) -> str | None:
        if filename == "RECORD":
            return "".join(f"{Path(f).as_posix()},sha256=x,1\n" for f in self.files)
        if filename == install_binding.SCM_VERSION_FILENAME:
            return self._scm_version
        return None


@pytest.fixture
def wheel_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site_packages = tmp_path / "venv" / "site-packages"
    relative = Path("yoke_contracts/execution_provenance.py")
    module_file = site_packages / relative
    module_file.parent.mkdir(parents=True)
    module_file.write_text("")
    monkeypatch.setattr(
        install_binding,
        "_distribution",
        lambda _name: _Distribution(
            site_packages, (relative,), f'{{"node": "g{COMMIT}"}}'
        ),
    )
    monkeypatch.delenv("YOKE_BUILD_SHA", raising=False)
    return module_file


def test_provenance_reads_the_wheel_commit(wheel_module: Path) -> None:
    probed = collect_execution_provenance(module_file=str(wheel_module), env={})

    assert probed["install_kind"] == "installed_wheel"
    assert probed["source_sha"] == COMMIT


def test_build_sha_still_wins_over_the_wheel_commit(wheel_module: Path) -> None:
    probed = collect_execution_provenance(
        module_file=str(wheel_module), env={"YOKE_BUILD_SHA": "c" * 40}
    )

    assert probed["source_sha"] == "c" * 40


def test_runtime_identity_build_falls_back_to_the_wheel_commit(
    wheel_module: Path,
) -> None:
    packet = build_runtime_identity(module_file=wheel_module)

    assert packet["build"] == COMMIT


def test_wheel_ownership_resolves_only_the_recorded_module(
    wheel_module: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    relative = Path("yoke_contracts/execution_provenance.py")
    installed = install_binding._distribution("yoke-contracts")
    installed.files = tuple(Path(f"other/module_{i}.py") for i in range(3000)) + (relative,)
    located = []
    original = installed.locate_file

    def locate(path):
        located.append(path)
        return original(path)

    monkeypatch.setattr(installed, "locate_file", locate)
    monkeypatch.setattr(install_binding, "_distribution", lambda name: installed)
    assert install_binding.distribution_source_commit_for_module(
        "yoke-contracts", wheel_module,
    ) == COMMIT
    assert located == ["", relative.as_posix()]


def test_wheel_ownership_refuses_unrecorded_module(
    wheel_module: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    installed = install_binding._distribution("yoke-contracts")
    installed.files = (Path("other/execution_provenance.py"),)
    monkeypatch.setattr(install_binding, "_distribution", lambda name: installed)
    assert install_binding.distribution_source_commit_for_module(
        "yoke-contracts", wheel_module,
    ) == ""


def test_wheel_ownership_refuses_recorded_symlink_outside_distribution(
    wheel_module: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("")
    wheel_module.unlink()
    wheel_module.symlink_to(outside)
    assert install_binding.distribution_source_commit_for_module(
        "yoke-contracts", wheel_module,
    ) == ""


def test_wheel_ownership_reads_the_dist_info_on_sys_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real reader finds the wheel's dist-info without wheel metadata imports."""
    site = tmp_path / "site-packages"
    module = site / "yoke_contracts" / "execution_provenance.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    dist_info = site / "yoke_contracts-7.8.9.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: yoke-contracts\nVersion: 7.8.9\n\n"
        "Version: not-a-header\n"
    )
    (dist_info / install_binding.SCM_VERSION_FILENAME).write_text(
        f'{{"node": "g{COMMIT}"}}'
    )
    missing = "".join(f"gone/m{i}.py,sha256=x,1\n" for i in range(3000))
    (dist_info / "RECORD").write_text(
        missing + "yoke_contracts/execution_provenance.py,sha256=x,1\n"
    )
    shadow = tmp_path / "earlier"
    shadow.mkdir()
    (shadow / "other_dist-1.0.dist-info").mkdir()
    monkeypatch.setattr("sys.path", [str(tmp_path / "missing"), str(shadow), str(site)])

    assert install_binding.distribution_source_commit_for_module(
        "yoke-contracts", module
    ) == COMMIT
    assert install_binding.distribution_version_for_module(
        "yoke_contracts", module
    ) == "7.8.9"


def test_wheel_ownership_refuses_a_name_no_sys_path_entry_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = tmp_path / "site-packages" / "yoke_contracts" / "execution_provenance.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    monkeypatch.setattr("sys.path", [str(tmp_path / "site-packages")])

    with pytest.raises(ModuleNotFoundError, match="yoke-contracts"):
        install_binding._distribution("yoke-contracts")
    assert install_binding.distribution_version_for_module(
        "yoke-contracts", module
    ) == ""
