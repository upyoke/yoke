"""Shared dispatch descriptors — the cross-harness substrate for sub-agent spawn.

Every Yoke skill dispatches role-typed sub-agents (engineer, tester, architect,
simulator, boss, product-manager, product-designer). Each harness
exposes that spawn primitive differently:

- **Claude Code** renders an `Agent` tool call with `subagent_type: "yoke-<role>"`
  and a `prompt: |` block.
- **Codex** invokes the `yoke-<role>` custom agent installed once per machine
  in its personal ``agents/`` folder.

A `DispatchDescriptor` names the role and the spawn semantics; `render_for_harness`
emits the harness-shaped invocation. Skills consume the rendered string verbatim
and never name harness-specific symbols themselves.

Result-ingestion shape is also descriptor-owned: each role declares a
`result_schema` (VERDICT line, SUBMISSION-CHECKS block) so the
parent skill knows how to parse the return regardless of harness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from yoke_core.domain.harness_capability_registry import HARNESS_UNIVERSE


# Canonical role names. Each role corresponds to `runtime/agents/<role>.md` and
# a `yoke-<role>` agent each harness installs once per machine.
ROLES: Final[tuple[str, ...]] = (
    "engineer",
    "tester",
    "architect",
    "simulator",
    "boss",
    "product-manager",
    "product-designer",
)


# Result-parsing markers. Each role's adapter emits some subset of these in its
# final response. Parent skills pick fields from this schema by role.
SUBMISSION_CHECKS_BLOCK: Final[str] = "---SUBMISSION-CHECKS-START---"
VERDICT_PASS_FAIL: Final[str] = "VERDICT: PASS|FAIL"
VERDICT_READY_NOT_READY_CAVEATS: Final[str] = "VERDICT: READY|NOT_READY|CAVEATS"
VERDICT_SIMULATION: Final[str] = "SIMULATION: CLEAN|GAPS FOUND"


# Per-role parseable-result schema. Both harnesses' renderings reference the
# same schema entry so the parent skill parses identically regardless of harness.
ROLE_RESULT_SCHEMA: Final[dict[str, tuple[str, ...]]] = {
    "engineer": (SUBMISSION_CHECKS_BLOCK,),
    "tester": (VERDICT_PASS_FAIL,),
    "architect": (),
    "simulator": (VERDICT_SIMULATION,),
    "boss": (VERDICT_READY_NOT_READY_CAVEATS,),
    "product-manager": (),
    "product-designer": (),
}


# Dispatch kinds. The descriptor names the spawn semantics so the renderer can
# emit the correct surface even when a future harness adds a third primitive.
DISPATCH_KIND_SUBAGENT: Final[str] = "subagent"


@dataclass(frozen=True)
class DispatchDescriptor:
    """A role-shaped dispatch contract independent of harness primitive.

    `role` is one of `ROLES`. `dispatch_kind` is `DISPATCH_KIND_SUBAGENT` for
    all current cases (Claude `Agent`-tool spawn / Codex named custom agent). `extras` carries optional invocation metadata such as the
    Claude `model` override (e.g. `"opus"` for retry attempts).
    """

    role: str
    dispatch_kind: str = DISPATCH_KIND_SUBAGENT
    extras: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(
                f"unknown dispatch role {self.role!r}; expected one of {ROLES}"
            )
        if self.dispatch_kind != DISPATCH_KIND_SUBAGENT:
            raise ValueError(
                f"unsupported dispatch_kind {self.dispatch_kind!r}; "
                f"only {DISPATCH_KIND_SUBAGENT!r} is defined today"
            )

    @property
    def subagent_type(self) -> str:
        """Stable adapter name shared across both harnesses."""
        return f"yoke-{self.role}"

    @property
    def result_schema(self) -> tuple[str, ...]:
        """Final-response markers a parent skill expects from this role."""
        return ROLE_RESULT_SCHEMA[self.role]


def render_for_harness(descriptor: DispatchDescriptor, harness_id: str) -> str:
    """Emit the harness-shaped sub-agent invocation snippet.

    The returned string is drop-in for skill prose: Claude renders a YAML-like
    Agent-tool block, Codex renders a custom-agent invocation that names the
    `yoke-<role>` agent.
    """
    if harness_id not in HARNESS_UNIVERSE:
        raise ValueError(
            f"unknown harness_id {harness_id!r}; expected one of {HARNESS_UNIVERSE}"
        )
    if harness_id == "claude-code":
        return _render_claude(descriptor)
    if harness_id == "codex":
        return _render_codex(descriptor)
    if harness_id == "cursor":
        return _render_cursor(descriptor)
    # Defensive: HARNESS_UNIVERSE membership has already been checked, so any
    # harness id reaching here is a renderer gap, not invalid input.
    raise NotImplementedError(
        f"no dispatch renderer for harness_id={harness_id!r}; "
        f"add a branch when extending HARNESS_UNIVERSE"
    )


def _render_claude(descriptor: DispatchDescriptor) -> str:
    """Render the Claude `Agent`-tool prose snippet: an `Agent tool:`
    header, a `subagent_type:` line, optional `model:` override from `extras`,
    and a `prompt: |` block placeholder the caller fills in.
    """
    lines = ["Agent tool:", f' subagent_type: "{descriptor.subagent_type}"']
    for key, value in descriptor.extras:
        if key == "model":
            lines.append(f' model: "{value}"')
    lines.append(" prompt: |")
    return "\n".join(lines)


def _render_codex(descriptor: DispatchDescriptor) -> str:
    """Render the Codex custom-agent invocation snippet.

    Codex spawns a custom agent by name; Yoke installs each one once per
    machine in Codex's personal ``agents/`` folder. The invocation shape is
    the agent name plus a `prompt:` block placeholder; the parent skill fills
    the prompt body.

    A Codex subagent runs on its own thread, and the two channels it
    reaches Yoke through resolve identity differently. Hook telemetry
    lands on the parent because Codex names the parent in the hook
    payload. The subagent's own shell has only its environment, where
    ``CODEX_THREAD_ID`` is the *child*; it resolves to the parent solely
    because ``CODEX_SESSION_ID`` sits ahead of it in the canonical chain
    (:mod:`yoke_contracts.session_identity`). Nothing here is inherited
    in-process, and no auxiliary identity-propagation row is involved.
    """
    lines = [f'codex agent: "{descriptor.subagent_type}"']
    for key, value in descriptor.extras:
        if key == "model":
            lines.append(f' model: "{value}"')
    lines.append(" prompt: |")
    return "\n".join(lines)


def _render_cursor(descriptor: DispatchDescriptor) -> str:
    """Render the Cursor subagent invocation snippet.

    Cursor dispatches to a named custom agent through its Task tool; the
    ``subagent_type`` field carries the adapter name discovered from
    ``.cursor/agents/<name>.md``. Each Cursor subagent runs under its own
    session id — the parent session is recovered from
    ``parent_conversation_id`` on the subagent lifecycle events and from
    the top-level transcript path in hook process environments — so
    control-plane attribution folds into the parent session's container.
    """
    lines = ["Task tool:", f' subagent_type: "{descriptor.subagent_type}"']
    for key, value in descriptor.extras:
        if key == "model":
            lines.append(f' model: "{value}"')
    lines.append(" prompt: |")
    return "\n".join(lines)
