# Machine skills and agents

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Agents](index.md) > Machine skills and agents
<!-- /yoke:breadcrumbs -->

## The yoke skill and named agents

The full `yoke` skill and the named agents (`yoke-engineer`, `yoke-tester` and
the other roles) install once per machine from the Yoke package, so `/yoke`
and named agents work in a checkout with no Yoke files. The skill goes to the
same places as `yoke-global` below (`~/.agents/skills/yoke`, plus a real-folder
copy in `~/.claude/skills/yoke`). Each harness gets its agents in `agents/`
under its home: `~/.claude/agents`, `$CODEX_HOME/agents` (default
`~/.codex/agents`) and `~/.cursor/agents`. Each agent carries the rules
pointer, and its doc and reference paths point into the installed package.
Setup, `yoke doctor run --only harness-setup --fix` and every session start
keep them current, so a release update reaches them at the next session.
Cursor CLI does not dispatch personal named agents; each manifest's
`personal_agents` field records that.

Yoke changes or removes an agent or the skill folder only while it is still
Yoke's: Yoke recorded the path, and the content still has text Yoke ships. For
an agent, that is the `Yoke rules: read` line. For the skill folder, it is the
`# Yoke — Command Router` heading in `SKILL.md`, or the `# /yoke help` heading
in `help/SKILL.md` when `SKILL.md` is missing. A link is never Yoke's.

- **Your own file, folder or link at one of these paths** stays. Install and
  repair refuse with `skill_agents_path_not_owned` and name the path: move it
  aside, then run `yoke doctor run --only harness-setup --fix`, which works
  outside a project. `yoke uninstall` and the cleanup of agents a release no
  longer ships also keep it.
- **Edits to Yoke's copies** do not last. Repair restores an edited agent that
  still has its `Yoke rules: read` line. It also restores the whole skill
  folder, which removes files you added there. For your own version, use a
  different name.

`yoke uninstall` removes Yoke's copies. It removes an agents folder only if
Yoke created that folder and it is now empty.

## When an install needs a retry

For each named agent, skill folder or Claude rules pointer, Yoke holds the
harness settings ledger lock while it checks ownership, writes the path and
saves any new record. An install that finds the lock busy leaves the path as
it was. For `yoke-global`, run `yoke setup` again after the other operation
finishes. For other paths, run `yoke doctor run --only harness-setup --fix`
again. Rules-pointer failures can appear on any hook. The session continues.

If a write or ledger save leaves a newly created agent, skill folder or rules
file without a record, Yoke names the path. Address the error, move that path
aside and run the doctor fix again. A failed save may also name unrecorded
parent folders. Leave those folders in place.

If Yoke finds an existing, matching `yoke-global` folder and fails to save its
record, leave that folder in place. Fix the reported error and run
`yoke setup` again to record it. The doctor fix skips an already-current skill.

## Outside a project: yoke-global

The other user-level skill is `yoke-global`, for a session opened outside
every Yoke project: it checks the machine, picks
or adds the project and names the folder where a new session does the work.
Its startup orientation names the skill as the next action. Setup places it
in `~/.agents/skills/yoke-global`, which Codex and Cursor read natively,
and writes the same skill file to `~/.claude/skills/yoke-global` for Claude
Code; the harness setup reconcile keeps both current. The Claude copy is
a real folder, not a link, so Claude started over native Windows SSH, which
does not follow a junction its user created, still finds it. A harness whose
home folder is absent is skipped. Each manifest's
`global_skill` field states its placement. `yoke uninstall` removes both
paths, and any parent folder setup created for them once it is empty. An
existing path Yoke did not create refuses as
`global_skill_path_not_owned`; move it aside, then run
`yoke doctor run --only harness-setup --fix`, which works outside a project.

## Related

- [Native discovery](harness-discovery.md)
- [Doctor](../operations/doctor.md)
