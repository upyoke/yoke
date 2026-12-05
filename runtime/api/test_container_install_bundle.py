"""The runtime image must serve its complete packaged tree and render a bundle."""

from pathlib import Path

import pytest

from yoke_core.domain import install_bundle
from yoke_core.domain.install_bundle_tree_build import write_tree
from yoke_core.tools.container_bundle_validation import (
    REQUIRED_TREE_FILES,
    ContainerBundleError,
    verify_project_bundle,
)


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def image_tree(tmp_path, monkeypatch):
    """Serve the tree the wheel build writes, as an installed wheel would."""
    root = tmp_path / "install_bundle_tree"
    write_tree(target_root=ROOT, dest=root)
    monkeypatch.delenv("YOKE_SERVER_TREE_ROOT", raising=False)
    monkeypatch.setattr(install_bundle, "source_checkout_root", lambda f: None)
    monkeypatch.setattr(install_bundle, "packaged_tree_root", lambda: root)
    return root


def test_image_renders_a_bundle_from_its_packaged_tree(image_tree):
    bundle = verify_project_bundle()
    assert bundle["project_slug"] == "image-check"
    assert bundle["project_contract_files"]
    assert bundle["files"] == []


def test_image_gate_refuses_a_declared_tree_override(image_tree, tmp_path, monkeypatch):
    monkeypatch.setenv("YOKE_SERVER_TREE_ROOT", str(tmp_path))
    with pytest.raises(ContainerBundleError, match="IMAGE_SERVER_TREE_NOT_PACKAGED"):
        verify_project_bundle()


@pytest.mark.parametrize("relative", REQUIRED_TREE_FILES)
def test_missing_image_file_fails_the_gate(image_tree, relative):
    (image_tree / relative).unlink()
    with pytest.raises(ContainerBundleError, match="IMAGE_TREE_INCOMPLETE"):
        verify_project_bundle()


def test_docker_build_gates_the_installed_packaged_tree():
    dockerfile = (ROOT / "Dockerfile").read_text()
    gate = "python -m yoke_core.tools.container_image_validation"
    assert gate in dockerfile
    assert "stage-source-files" not in dockerfile
    assert dockerfile.index("uv pip install") < dockerfile.index(gate)
    from yoke_core.tools import container_image_validation
    import inspect

    source = inspect.getsource(container_image_validation)
    assert "verify_project_bundle()" in source
    assert "verify_installed_boot" in source
