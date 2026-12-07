# Harness manifest: personal agents

The `personal_agents` object of [`manifest.json`](manifest-schema.md) is
rendered from `yoke_contracts.harness_personal_agents.HARNESS_PERSONAL_AGENTS`.
It says where the harness discovers Yoke's named agents and the full `yoke`
skill once per machine, and whether it dispatches the agents from there. The
`yoke` skill is the only Yoke entry point, including for a session opened
outside every Yoke project.

The skill lives once, in `~/.agents/skills/yoke`, which Codex and Cursor read
natively. Claude Code reads only `~/.claude/skills`, so it gets a real-folder
copy there, never a link: native Windows SSH sessions do not follow a
user-created junction.

`yoke setup`, `yoke doctor run --only harness-setup --fix` and every
session-start hook install both from the installed Yoke package
(`yoke_contracts.machine_skill_agents_install`) for every harness whose home
folder exists. Each agent gets the rules pointer line. The agents name docs as
`docs/public/...` from the package root and skill pages link them relatively;
install rewrites those, and the agents' `.claude/agents/references/` paths, to
absolute paths in the package
(`yoke_contracts.shipped_tree_paths.rewrite_tree_paths`), so neither needs
project files. The installer holds the harness settings ledger lock while it
checks ownership, writes each path and saves any new record for uninstall.
If the lock is busy, retry the install. A failed save names the paths left
without a record. An agent a later release stops shipping is removed on the
next install. Each of these steps first checks that the content is still
Yoke's (`yoke_contracts.skill_agents_ownership`).

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the fact. |
| `agents_dir` | string | Personal folder the harness reads named agents from. |
| `bundle_source` | string | Folder in the Yoke package the agents are copied from. |
| `suffix` | string | Agent file suffix. |
| `format` | string | `markdown`: frontmatter then body; the pointer follows the frontmatter. `codex_toml`: the pointer opens `developer_instructions`. |
| `skill` | string | Name of the full skill installed beside the agents: `yoke`. |
| `user_skills_dir` | string | User-level folder the harness reads skills from. |
| `skill_placement` | string | `shared`: the harness reads `shared_skill_dir` natively. `copy`: Yoke writes the same skill files into a real folder in `user_skills_dir`. |
| `shared_skill_dir` | string | The shared skill folder Codex and Cursor read. |
| `skill_evidence` | string | What was observed about the skill placement, and when. |
| `dispatch` | string | `supported` where a live session dispatched a personal named agent; `deferred` where it did not. |
| `verified_on_surface` | string | Session surface where that was observed. Empty until observed. |
| `evidence` | string | What was observed, and when. |

The `yoke-*` agent paths and the `yoke` skill folder are always Yoke's. A file,
folder or link there that differs from what Yoke wrote (its record keeps the
SHA-256) is moved to `<harness home>/yoke-backups/<UTC time>/<name>` before
Yoke's copy is written and recorded; Yoke's unchanged earlier copy is updated
in place, and an exact copy is just recorded. Setup and doctor name each backup. A
package without the skill or agents reports `skill_agents_not_shipped`:
reinstall Yoke.
