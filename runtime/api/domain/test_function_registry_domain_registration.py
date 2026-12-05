"""One domain can register alone, and full registration still covers every domain once."""

from __future__ import annotations

import subprocess
import sys

import pytest

from yoke_core.domain import yoke_function_dispatch, yoke_function_registry
from yoke_core.domain.handlers import __init_register__ as catalog
from yoke_core.domain.handlers import _register_onboard_checklist as checklist

_CHECKLIST_READ = "onboard.checklist.get"
_OTHER_DOMAIN_FUNCTION = "actors.state.set"


@pytest.fixture
def empty_registry(monkeypatch):
    yoke_function_registry.reset_registry_for_tests()
    yield
    yoke_function_registry.reset_registry_for_tests()
    catalog.register_all_handlers()


def _full_catalog_ids() -> set[str]:
    yoke_function_registry.reset_registry_for_tests()
    catalog.register_all_handlers()
    ids = {entry.function_id for entry in yoke_function_registry.list_entries()}
    yoke_function_registry.reset_registry_for_tests()
    return ids


def _ids() -> set[str]:
    return {entry.function_id for entry in yoke_function_registry.list_entries()}


def test_narrow_registration_then_full_registration_covers_every_domain_once(
    empty_registry,
) -> None:
    expected = _full_catalog_ids()
    yoke_function_registry.register_domain(checklist)
    assert yoke_function_registry.lookup(_CHECKLIST_READ) is not None
    assert yoke_function_registry.lookup(_OTHER_DOMAIN_FUNCTION) is None

    catalog.register_all_handlers()

    assert _ids() == expected
    assert len(yoke_function_registry.registered_domains()) == len(
        catalog._DOMAIN_REGISTRARS
    )


def test_full_registration_then_narrow_registration_changes_nothing(
    empty_registry,
) -> None:
    catalog.register_all_handlers()
    before = _ids()

    yoke_function_registry.register_domain(checklist)
    catalog.register_all_handlers()

    assert _ids() == before


def test_dispatch_keeps_a_narrow_load_for_its_own_function(empty_registry) -> None:
    yoke_function_registry.register_domain(checklist)

    yoke_function_dispatch._ensure_handlers_registered(_CHECKLIST_READ)

    assert yoke_function_registry.lookup(_OTHER_DOMAIN_FUNCTION) is None
    assert yoke_function_registry.registered_domains() == {checklist.__name__}


def test_dispatch_of_another_domain_after_a_narrow_load_registers_the_rest(
    empty_registry,
) -> None:
    expected = _full_catalog_ids()
    yoke_function_registry.register_domain(checklist)

    yoke_function_dispatch._ensure_handlers_registered(_OTHER_DOMAIN_FUNCTION)

    assert _ids() == expected


def test_a_registrar_that_fails_midway_is_rolled_back_and_fails_the_same_way(
    empty_registry,
) -> None:
    class FailsAfterRegistering:
        __name__ = "fails_after_registering"

        @staticmethod
        def register(registry) -> None:
            checklist.register(registry)
            raise RuntimeError("registrar failed")

    for _ in range(2):
        with pytest.raises(RuntimeError, match="registrar failed"):
            yoke_function_registry.register_domain(FailsAfterRegistering)
        assert yoke_function_registry.lookup(_CHECKLIST_READ) is None
    assert yoke_function_registry.registered_domains() == frozenset()


def test_narrow_registration_never_imports_the_whole_catalog() -> None:
    probe = (
        "import sys\n"
        "from yoke_core.domain import yoke_function_registry as registry\n"
        "from yoke_core.domain.handlers import _register_onboard_checklist as r\n"
        "registry.register_domain(r)\n"
        f"assert registry.lookup({_CHECKLIST_READ!r}) is not None\n"
        "print('yoke_core.domain.handlers.__init_register__' in sys.modules)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False", result.stderr


def test_a_reset_registry_refilled_by_one_domain_still_serves_every_function(
    empty_registry,
) -> None:
    """A narrow load after a reset must not pass for the whole catalog.

    Order on one test worker: a dispatch registers the full catalog, a test
    resets the registry, a hook-path probe registers only the sessions
    domain, and a later dispatch asks for another domain's function.
    """
    expected = _full_catalog_ids()
    yoke_function_dispatch._ensure_handlers_registered(_OTHER_DOMAIN_FUNCTION)
    yoke_function_registry.reset_registry_for_tests()
    yoke_function_registry.register_domain(
        "yoke_core.domain.handlers._register_sessions"
    )

    yoke_function_dispatch._ensure_handlers_registered("resync.compare_prefetch")

    assert yoke_function_registry.lookup("resync.compare_prefetch") is not None
    assert _ids() == expected
