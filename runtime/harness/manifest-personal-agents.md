# Harness manifest: personal agents

The `personal_agents` object of [`manifest.json`](manifest-schema.md) is
rendered from `yoke_contracts.harness_personal_agents.HARNESS_PERSONAL_AGENTS`.
It says where the harness discovers Yoke's named agents once per machine and
whether it dispatches them from there. The full `yoke` skill installs beside
them in the [global skill](manifest-global-skill.md) placement, under the name
`yoke`.

`yoke setup`, `yoke doctor run --only harness-setup --fix` and every
session-start hook install both from the installed Yoke package
(`yoke_contracts.machine_skill_agents_install`) for every harness whose home
folder exists. Each agent gets the rules pointer line, and its `.yoke/docs/`
and `.claude/agents/references/` paths are rewritten to the package's
`docs/public/` and `runtime/harness/claude/agents/references/`, so it needs no
project files. The installer holds the harness settings ledger lock while it
checks ownership, writes each path and saves any new record for uninstall.
If the lock is busy, retry the install. A failed save names the paths left
without a record. An agent a later release stops shipping is removed on the
next install while its content is still Yoke's
(`yoke_contracts.skill_agents_ownership`).

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the fact. |
| `agents_dir` | string | Personal folder the harness reads named agents from. |
| `bundle_source` | string | Folder in the Yoke package the agents are copied from. |
| `suffix` | string | Agent file suffix. |
| `format` | string | `markdown`: frontmatter then body; the pointer follows the frontmatter. `codex_toml`: the pointer opens `developer_instructions`. |
| `skill` | string | Name of the full skill installed beside the agents: `yoke`. |
| `dispatch` | string | `supported` where a live session dispatched a personal named agent; `deferred` where it did not. |
| `verified_on_surface` | string | Session surface where that was observed. Empty until observed. |
| `evidence` | string | What was observed, and when. |

A file, folder or link at an install path that Yoke did not record, or that no
longer holds Yoke's content, is never overwritten or removed: install reports `skill_agents_path_not_owned` with the path and
the recovery step (move it aside, then run
`yoke doctor run --only harness-setup --fix`). A package without the skill or
agents reports `skill_agents_not_shipped`: reinstall Yoke.
