"""Rewrite the tree paths shipped skill and agent text names to absolute paths.

The ``yoke`` skill and the named agents ship inside the install-bundle tree
(:func:`yoke_contracts.agent_rules_pointer.shipped_tree_root`) and are copied
once per machine into each harness's home. Their text names Yoke's docs and
agent references the way a reader in the tree or in a Yoke source checkout
finds them:

* docs as ``docs/public/...`` from the tree root (agents and their
  references), or as a relative link that climbs to it from a skill page
  (``../../../../docs/public/...``);
* agent references as ``.claude/agents/references/...``.

A machine copy lives outside the tree, so :func:`rewrite_tree_paths` points
each of those at the absolute path inside the tree before install writes it.
"""

from __future__ import annotations

import re
from pathlib import Path

#: The project-relative agent references folder and the tree folder it names.
AGENT_REFERENCES = (
    ".claude/agents/references/",
    "runtime/harness/claude/agents/references/",
)
#: The shipped docs folder, relative to the tree root.
DOCS_FOLDER = "docs/public/"
# ``docs/public/`` named from the tree root or by ``../`` steps climbing to it;
# a ``docs/public/`` inside a longer path is left alone.
_DOCS_REFERENCE = re.compile(r"(?<![\w./-])(?:\.\./)*" + re.escape(DOCS_FOLDER))


def rewrite_tree_paths(text: str, tree: Path) -> str:
    """*text* with its docs and agent-reference paths absolute in *tree*."""
    root = tree.as_posix()
    project_path, tree_path = AGENT_REFERENCES
    text = text.replace(project_path, f"{root}/{tree_path}")
    return _DOCS_REFERENCE.sub(lambda _match: f"{root}/{DOCS_FOLDER}", text)


__all__ = ["AGENT_REFERENCES", "DOCS_FOLDER", "rewrite_tree_paths"]
