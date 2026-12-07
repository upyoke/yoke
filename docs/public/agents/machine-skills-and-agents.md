# Machine skills and agents

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Agents](index.md) > Machine skills and agents
<!-- /yoke:breadcrumbs -->

## The yoke skill and named agents

The full `yoke` skill and the named agents (`yoke-engineer`, `yoke-tester` and
the other roles) install once per machine from the Yoke package, so `/yoke`
and named agents work in a checkout with no Yoke files. The skill lives in
`~/.agents/skills/yoke`, which Codex and Cursor read natively, and Claude Code
gets a real-folder copy in `~/.claude/skills/yoke`. The copy is not a link, so
Claude started over native Windows SSH, which does not follow a junction its
user created, still finds it. A harness whose home folder is absent is
skipped. Each harness gets its agents in `agents/`
under its home: `~/.claude/agents`, `$CODEX_HOME/agents` (default
`~/.codex/agents`) and `~/.cursor/agents`. Each agent carries the rules
pointer, and its doc and reference paths point into the installed package.
Setup, `yoke doctor run --only harness-setup --fix` and every session start
keep them current, so a release update reaches them at the next session.
Cursor CLI does not dispatch personal named agents; each manifest's
`personal_agents` field records that and the skill placement.

The `yoke-*` agent files and the `yoke` skill folder are always Yoke's. Setup,
the doctor fix, update and session start write Yoke's copy there and record it.

- **Anything at one of these paths that differs from what Yoke wrote** is
  moved aside first, to `<harness home>/yoke-backups/<UTC time>/<name>`,
  outside the folders a harness loads agents and skills from. That includes
  your own file, folder or link, and Yoke's copy after you edited it or added
  files to the skill folder. Yoke's record keeps a SHA-256 of each copy it
  writes, so its own unchanged copy from an earlier release is updated in place
  with no backup. Setup's summary, Setup's `skill_agents` row and every later
  `yoke doctor run` name the latest backups and count older ones. A copy that
  already matches Yoke's exactly is just recorded, with no backup. Uninstall
  removes Yoke's unchanged copy, keeps one you changed, and keeps the backups. For your own agent or skill,
  use a name that does not start with `yoke`.
- **Retired agents** that a release no longer ships are removed only while Yoke
  recorded them and they still hold what Yoke wrote; your replacement or
  edited copy stays.

`yoke uninstall` removes Yoke's copies. It removes an agents folder only if
Yoke created that folder and it is now empty.

## When an install needs a retry

For each named agent, skill folder or Claude rules pointer, Yoke holds the
harness settings ledger lock while it checks ownership, writes the path and
saves any new record. An install that finds the lock busy leaves the path as
it was; run `yoke doctor run --only harness-setup --fix` again after the other
operation finishes. Rules-pointer failures can appear on any hook. The session
continues.

If a write or ledger save leaves a newly created agent, skill folder or rules
file without a record, Yoke names the path. Address the error and run the doctor
fix again: it records an agent or skill copy that still matches, and backs up
and replaces one that changed. A failed save may also name unrecorded parent
folders. Leave those folders in place.

Setup's approval-mode, sandbox and hook settings for Claude Code, Codex and
Cursor follow the same rule: Yoke writes each one only while it holds the
ledger lock and saves its record in the same hold. A busy lock leaves the
setting unchanged and names the retry. A setting Yoke changed but could not
record fails Setup's row, because uninstall could not revert it. A later setup
or doctor fix records an unattended value it finds already set without a
record, so uninstall reverts it.

## Outside a project: /yoke outside

The `yoke` skill is the only Yoke entry point, including for a session opened
outside every Yoke project. There, `/yoke outside` checks the machine, picks
or adds the project and names the folder where a new session does the work.
The startup orientation of such a session names it as the next action.

## Related

- [Native discovery](harness-discovery.md)
- [Doctor](../operations/doctor.md)
