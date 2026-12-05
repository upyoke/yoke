"""Where Yoke's public docs are read, and the URL of one page.

The public docs are authored in ``docs/public`` and published at
:data:`PUBLIC_DOCS_URL`, one route per page without its ``.md`` suffix
(``verification/walking.md`` → ``/docs/verification/walking``; a folder's
``index.md`` is the folder's route). Help text, refusals and doctor messages
name a page by its URL, so they read the same inside a project, outside every
project and on a machine with no Yoke checkout.
"""

from __future__ import annotations

#: The published docs root; every page URL starts with it.
PUBLIC_DOCS_URL = "https://upyoke.com/docs"


def public_doc_url(page: str) -> str:
    """The published URL of *page*, a ``docs/public``-relative ``.md`` path.

    An ``#anchor`` is kept: ``public_doc_url("agents/rules.md#names")`` is
    ``https://upyoke.com/docs/agents/rules#names``.
    """
    path, hash_mark, anchor = page.partition("#")
    if not path.endswith(".md"):
        raise ValueError(f"public doc page must end in .md: {page!r}")
    route = path.removesuffix(".md")
    if route == "index" or route.endswith("/index"):
        route = route.removesuffix("index").rstrip("/")
    url = f"{PUBLIC_DOCS_URL}/{route}" if route else PUBLIC_DOCS_URL
    return f"{url}{hash_mark}{anchor}"


__all__ = ["PUBLIC_DOCS_URL", "public_doc_url"]
