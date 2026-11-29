"""The head-SHA trailer a test verdict carries in ``items.test_results``."""

from __future__ import annotations

_HEAD_SHA = "a" * 40
_OTHER_SHA = "b" * 40
_PYTEST_PASS_OUTPUT = (
    "============================= test session starts ==============================\n"
    "collected 12 items\n\n"
    "tests/test_foo.py ............                                          [100%]\n\n"
    "============================== 12 passed in 1.42s =============================="
)

_PYTEST_FAILED_OUTPUT = (
    "============================= test session starts ==============================\n"
    "collected 12 items\n\n"
    "tests/test_foo.py ...F........                                          [100%]\n\n"
    "FAILED tests/test_foo.py::test_bar - AssertionError\n"
    "=========================== 1 failed, 11 passed ============================="
)


class TestVerdictHeadShaBinding:
    """Pure-function coverage for the head-SHA trailer helpers."""

    def test_format_and_extract_roundtrip(self) -> None:
        from yoke_core.domain.item_test_results_classify import (
            extract_verdict_head_sha,
            format_verdict_head_sha_trailer,
        )

        trailer = format_verdict_head_sha_trailer(_HEAD_SHA)
        assert _HEAD_SHA in trailer
        body = _PYTEST_PASS_OUTPUT + "\n\n" + trailer
        assert extract_verdict_head_sha(body) == _HEAD_SHA

    def test_format_rejects_non_sha(self) -> None:
        from yoke_core.domain.item_test_results_classify import (
            format_verdict_head_sha_trailer,
        )

        assert format_verdict_head_sha_trailer("") == ""
        assert format_verdict_head_sha_trailer("not-a-sha") == ""

    def test_extract_missing_returns_none(self) -> None:
        from yoke_core.domain.item_test_results_classify import (
            extract_verdict_head_sha,
        )

        assert extract_verdict_head_sha(_PYTEST_PASS_OUTPUT) is None
        assert extract_verdict_head_sha("") is None

    def test_extract_uses_last_occurrence(self) -> None:
        from yoke_core.domain.item_test_results_classify import (
            extract_verdict_head_sha,
            format_verdict_head_sha_trailer,
        )

        body = (
            format_verdict_head_sha_trailer(_OTHER_SHA)
            + "\n"
            + format_verdict_head_sha_trailer(_HEAD_SHA)
        )
        assert extract_verdict_head_sha(body) == _HEAD_SHA

    def test_trailer_does_not_perturb_classify(self) -> None:
        """The HTML-comment trailer must not change classification."""
        from yoke_core.domain.item_test_results_classify import (
            classify_test_results,
            format_verdict_head_sha_trailer,
        )

        assert (
            classify_test_results(_PYTEST_PASS_OUTPUT + "\n\n" + format_verdict_head_sha_trailer(_HEAD_SHA))
            == "passed"
        )
        assert (
            classify_test_results(_PYTEST_FAILED_OUTPUT + "\n\n" + format_verdict_head_sha_trailer(_HEAD_SHA))
            == "failed"
        )
