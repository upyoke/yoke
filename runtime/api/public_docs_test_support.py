"""Resolve a published docs URL to the ``docs/public`` page that serves it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from yoke_contracts.public_docs import PUBLIC_DOCS_URL

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs" / "public"
#: Every published page URL, with an optional anchor.
DOC_URL = re.compile(re.escape(PUBLIC_DOCS_URL) + r"((?:/\w[\w.-]*)*)(?:#([\w-]+))?")


def public_doc_source(url: str) -> Optional[Path]:
    """The ``docs/public`` file *url* publishes, or ``None`` when no page does."""
    match = DOC_URL.fullmatch(url.rstrip(".,;:"))
    if match is None:
        return None
    route = match.group(1).strip("/")
    candidates = (DOCS / f"{route}.md", DOCS / route / "index.md") if route else (DOCS / "index.md",)
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def heading_anchors(page: Path) -> set[str]:
    """GitHub-style anchors of every Markdown heading on *page*."""
    anchors = set()
    for line in page.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"#{1,6}\s+(.*)", line)
        if heading:
            text = re.sub(r"[^\w\s-]", "", heading.group(1).strip().lower())
            anchors.add(re.sub(r"\s", "-", text))
    return anchors


def unresolved_doc_url(url: str) -> Optional[str]:
    """Why *url* names no published page or heading, or ``None`` when it does."""
    match = DOC_URL.fullmatch(url.rstrip(".,;:"))
    page = public_doc_source(url)
    if match is None or page is None:
        return f"{url}: no docs/public page"
    anchor = match.group(2)
    if anchor and anchor not in heading_anchors(page):
        return f"{url}: {page.relative_to(REPO)} has no heading #{anchor}"
    return None
