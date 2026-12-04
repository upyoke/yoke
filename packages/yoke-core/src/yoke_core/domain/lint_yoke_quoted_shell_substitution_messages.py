"""Denial copy for the unasked shell-substitution lint."""

from __future__ import annotations

from yoke_contracts.hook_runner.denial_identity import attach_check_id

CHECK_ID = "lint-yoke-quoted-shell-substitution"
SUPPRESSION_TOKEN = "# lint:no-yoke-quoted-substitution-check"

SAFE_FORM = (
    "Pass free text on --stdin or --content-file from a quoted heredoc "
    "(<<'EOF'), which the shell does not expand:\n"
    "  yoke dash --title TITLE --stdin --execution-instructions-considered <<'EOF'\n"
    "  instruction that names `yoke items get` and $(whoami) literally\n"
    "  EOF\n"
    "  printf '%s' \"$instruction\" | yoke dash --title TITLE --stdin "
    "--execution-instructions-considered\n"
    "For a computed value, capture first, then pass the variable:\n"
    "  sha=$(git rev-parse HEAD)\n"
    '  yoke ... --source-ref "$sha"'
)

MERGE_ITEM_SAFE_FORM = (
    "`yoke merge item` has no --stdin; capture first, then pass the "
    "variables the command already accepts:\n"
    "  result=$(cat <<'EOF'\n"
    "  what changed\n"
    "  EOF\n"
    "  )\n"
    "  verification=$(cat <<'EOF'\n"
    "  evidence\n"
    "  EOF\n"
    "  )\n"
    '  yoke merge item PREFIX-N --result "$result" '
    '--verification "$verification"'
)

QUOTE_THE_DELIMITER = (
    "An unquoted delimiter leaves the body expanded, so quote it and the same "
    "text arrives literally:\n"
    "  cat > note.txt <<'E'\n"
    "  body that names `yoke items get` and $(whoami) literally\n"
    "  E\n"
    "When the body needs a computed value, compute it first and use the "
    "variable; a body that expands only $VAR passes:\n"
    "  d=$(date)\n"
    "  cat > note.txt <<E\n"
    "  written $d\n"
    "  E"
)

_ARGUMENT_HEADLINE = (
    "BLOCKED: a `yoke` invocation carries backticks or $( inside a "
    "double-quoted argument."
)
_HEREDOC_HEADLINE = (
    "BLOCKED: a heredoc's delimiter is unquoted, and its body carries "
    "backticks or $(."
)
_LABELS = {"argument": "Quoted argument", "heredoc": "Heredoc body"}
_HEADLINES = {"argument": _ARGUMENT_HEADLINE, "heredoc": _HEREDOC_HEADLINE}
_RECOVERIES = {"argument": SAFE_FORM, "heredoc": QUOTE_THE_DELIMITER}


def _is_merge_item(command: str) -> bool:
    return "merge item" in command


def format_reason(
    kind: str,
    text: str,
    suppression_seen: bool,
    command: str = "",
) -> str:
    preview = text if len(text) <= 160 else text[:157] + "..."
    recovery = MERGE_ITEM_SAFE_FORM if _is_merge_item(command) else _RECOVERIES[kind]
    body = (
        f"{_HEADLINES[kind]}\n\n"
        f"{_LABELS[kind]}: {preview!r}\n\n"
        "The shell runs those substitutions before the command starts, so "
        "the text the command receives is already substituted, and a "
        "substituted command that reads stdin can block forever. "
        f"{recovery}\n"
    )
    if suppression_seen:
        body += (
            f"\nSuppression token `{SUPPRESSION_TOKEN}` is recorded as audit "
            "evidence (outcome=suppression_attempted) but does NOT unblock."
        )
    return attach_check_id(body, check_id=CHECK_ID)
