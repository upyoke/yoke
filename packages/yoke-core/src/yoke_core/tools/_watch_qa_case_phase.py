"""Read the CI phase of a ``yoke qa case run`` from its output lines."""

from __future__ import annotations

import re

# The workflow-state token is captured, not just matched: the classifier
# wakes on a state change and stays silent while the state repeats, so it
# needs the token itself rather than the fact that a poll happened.
QA_CASE_WORKFLOW_STATUS_RE = re.compile(
    r"^\s*Workflow status:\s*(?P<state>\S+)",
)
# The gate's own run announcements: which run is covering this case, how to
# inspect it, how to cancel it, and any supplementary outcome detail. They
# are one-shot orientation rather than repeating ticks, so they emit
# immediately like a summary — but they are not the run's outcome and must
# not stand in for it.
QA_CASE_ANNOUNCEMENT_RE = re.compile(r"^#\s*qa case run:")
_COVERING_RUN_RE = re.compile(
    r"^#\s*qa case run:.* (?:dispatched|attached) run=\d+",
)


class CiPollPhase:
    """Say when a gate only polls a CI run that a second call would rejoin.

    The gate names its covering run, records that run's wait, and only then
    prints a status poll. It announces anything else it does, including the
    end of polling, so each announcement closes the phase until the next
    poll. Runners that name no covering run never open it: a local command,
    or a standalone run that dispatches again each time.
    """

    def __init__(self) -> None:
        self._covered = False

    def __call__(self, line: str) -> bool | None:
        if QA_CASE_ANNOUNCEMENT_RE.search(line):
            self._covered = self._covered or bool(_COVERING_RUN_RE.search(line))
            return False
        if self._covered and QA_CASE_WORKFLOW_STATUS_RE.search(line):
            return True
        return None


__all__ = [
    "CiPollPhase",
    "QA_CASE_ANNOUNCEMENT_RE",
    "QA_CASE_WORKFLOW_STATUS_RE",
]
