"""Client-safe project contract install policy constants."""

from __future__ import annotations

# Per-entry install policy: write only when the file is absent; never
# overwrite on refresh. The only policy this CLI generation understands.
SEED_IF_MISSING = "seed_if_missing"

# Surfaces a bundle must never name as contract files: generated board
# views, the retired static art example, runtime/state directories,
# machine-level config, and rendered strategy views.
FORBIDDEN_CONTRACT_RELATIVE_PATHS = (
    ".yoke/BOARD.md",
    ".yoke/BOARD.md.ts",
    ".yoke/board-art.example",
    ".yoke/install.json",
    ".yoke/install-pending.json",
    ".yoke/generated",
    ".yoke/qa-artifacts",
    ".yoke/scratch",
    ".yoke/sessions",
    ".yoke/backups",
    ".yoke/strategy",
    ".codex/config.toml",
)

__all__ = [
    "FORBIDDEN_CONTRACT_RELATIVE_PATHS",
    "SEED_IF_MISSING",
]
