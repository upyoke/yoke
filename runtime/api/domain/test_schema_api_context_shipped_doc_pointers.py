"""Packets may only point at docs a reader outside the Yoke repo can open.

Packet bodies travel two ways: managed-project session orientation renders the
main-agent packet, and every rendered subagent adapter carries its role's packet
verbatim. Both reach projects that are not Yoke checkouts and hold no Yoke docs,
so a packet names a doc by its published URL (``https://upyoke.com/docs/...``),
and every such URL must serve a real ``docs/public`` page and heading.
"""

from __future__ import annotations

import re

from runtime.api.public_docs_test_support import DOC_URL, unresolved_doc_url
from yoke_core.domain import schema_api_context as sac
from yoke_core.domain import schema_api_context_seed as seed


# Backticked path ending in .md with a `docs/` segment somewhere in it —
# the shape a repo-relative doc pointer takes.
_DOC_PATH = re.compile(r"`([^`\s]*docs/[^`\s]+\.md)`")


def _packets() -> dict[str, str]:
    packets = {f"topic {topic}": sac.render_topic_packet(topic) for topic in seed.TOPICS}
    packets.update({f"role {role}": sac.render_role_packet(role) for role in seed.ROLE_TOPICS})
    return packets


def test_no_packet_points_at_a_repo_relative_doc_path() -> None:
    offenders = sorted(
        f"{name}: {pointer}"
        for name, text in _packets().items()
        for pointer in _DOC_PATH.findall(text)
    )

    assert offenders == [], (
        "packets reach projects with no Yoke docs on disk; name the published "
        f"page (https://upyoke.com/docs/...) instead: {offenders}"
    )


def test_every_packet_docs_url_names_a_published_page() -> None:
    urls = {
        match.group(0)
        for text in _packets().values()
        for match in DOC_URL.finditer(text)
    }

    assert urls
    assert sorted(filter(None, map(unresolved_doc_url, urls))) == []


def test_the_path_pattern_recognizes_repo_relative_doc_pointers() -> None:
    # Guards the guard: a regex that matched nothing would make the first
    # test pass no matter what the packets say.
    sample = "see `docs/public/functions/index.md` plus `runtime/agents/notes.md`"

    assert _DOC_PATH.findall(sample) == ["docs/public/functions/index.md"]
