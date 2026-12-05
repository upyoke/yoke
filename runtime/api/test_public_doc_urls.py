"""Every published docs URL Yoke's code and docs name serves a real page.

Help text, refusals and doctor messages name docs by their published URL
(:mod:`yoke_contracts.public_docs`), which the site serves from
``docs/public``. A renamed page or heading must not leave a dead link.
"""

from __future__ import annotations

import subprocess

from runtime.api.public_docs_test_support import (
    DOC_URL,
    REPO,
    unresolved_doc_url,
)
from yoke_contracts.public_docs import PUBLIC_DOCS_URL, public_doc_url

# Templates that name the URL shape, not one page.
_SHAPE_ONLY = ("<concept>", "{path}", "<path")


def _tracked_text() -> dict[str, str]:
    listed = subprocess.run(
        ["git", "-C", str(REPO), "grep", "-l", PUBLIC_DOCS_URL, "--",
         ".", ":!docs/archive", ":!docs/teaching"],
        check=False, capture_output=True, text=True,
    ).stdout.split()
    return {rel: (REPO / rel).read_text(encoding="utf-8") for rel in listed}


def test_every_published_docs_url_names_a_page_and_heading() -> None:
    problems = []
    for rel, text in _tracked_text().items():
        for match in DOC_URL.finditer(text):
            tail = text[match.end():match.end() + 12]
            if any(tail.startswith(shape) for shape in _SHAPE_ONLY):
                continue
            problem = unresolved_doc_url(match.group(0))
            if problem:
                problems.append(f"{rel}: {problem}")
    assert problems == []


def test_public_doc_url_maps_pages_folders_and_anchors() -> None:
    assert public_doc_url("index.md") == PUBLIC_DOCS_URL
    assert public_doc_url("databases/index.md") == f"{PUBLIC_DOCS_URL}/databases"
    assert (
        public_doc_url("verification/walking.md#launch-a-walker")
        == f"{PUBLIC_DOCS_URL}/verification/walking#launch-a-walker"
    )
    assert unresolved_doc_url(public_doc_url("agents/rules.md#coordination")) is None
