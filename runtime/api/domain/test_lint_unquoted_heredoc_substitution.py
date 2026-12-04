"""Any unquoted heredoc whose body substitutes is refused, whatever reads it.

The recorded calls are whole Bash tool inputs from agent transcripts, with
homes and identifiers deidentified and the shell structure kept verbatim. The
incident call wrote a walker prompt through ``cat > f <<E`` for its ``$B``
expansion; the backtick-quoted command names in the body ran as command
substitutions, and one of them blocked on the harness's stdin.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_core.domain import lint_yoke_quoted_shell_substitution as lint

_RECORDED = json.loads(
    (Path(__file__).parent / "fixtures" / "heredoc_substitution_calls.json").read_text(
        encoding="utf-8"
    )
)


def _eval(command: str):
    return lint.evaluate_payload(
        {"tool_name": "Bash", "tool_input": {"command": command}}
    )


@pytest.mark.parametrize("call", _RECORDED, ids=[call["name"] for call in _RECORDED])
def test_recorded_calls(call):
    result = _eval(call["command"])
    if call["expected"] == "allow":
        assert result is None
        return
    assert result is not None
    reason, outcome = result
    assert outcome == "denied"
    assert "Heredoc body" in reason
    assert "<<'E'" in reason


def test_incident_refusal_names_quoting_and_computing_first():
    (incident,) = [c for c in _RECORDED if c["name"] == "incident_walker_prompt"]
    reason, _ = _eval(incident["command"])

    assert "delimiter is unquoted" in reason
    assert "cat > note.txt <<'E'" in reason
    assert "d=$(date)" in reason
    assert "$d" in reason


@pytest.mark.parametrize(
    "command",
    [
        "cat > f <<E\nrun `yoke say --session X --stdin` next\nE",
        "cat > f <<EOF\nlane head $(git rev-parse HEAD)\nEOF",
        "python3 - <<E\nprint('`x`')\nE",
        "x=$(cat <<E\nnamed `whoami`\nE\n)",
        "git status && cat <<-E | wc -l\n\tbody $(date)\n\tE",
    ],
)
def test_unquoted_heredoc_with_substitution_denies_for_any_command(command):
    result = _eval(command)

    assert result is not None
    assert result[1] == "denied"


@pytest.mark.parametrize(
    "command",
    [
        "cat > f <<'E'\nrun `yoke say --stdin` and $(whoami)\nE",
        'cat > f <<"E"\nrun `whoami`\nE',
        "cat > f <<\\E\nrun $(whoami)\nE",
        "cat > f <<E\nwritten $d by ${USER}\nE",
        "cat > f <<E\nan escaped \\`tick\\` and \\$(literal)\nE",
        "d=$(date); cat > f <<E\nwritten $d\nE",
    ],
)
def test_literal_or_variable_only_heredocs_allow(command):
    assert _eval(command) is None


def test_suppression_token_stays_audit_only_for_heredocs():
    command = (
        "cat > f <<E  # lint:no-yoke-quoted-substitution-check\nrun `whoami`\nE"
    )
    result = _eval(command)

    assert result is not None
    assert result[1] == "suppression_attempted"
