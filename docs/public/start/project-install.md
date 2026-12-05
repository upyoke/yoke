# Project installation

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Installation reference](index.md) > Project installation
<!-- /yoke:breadcrumbs -->

Install the operating layer in an existing project, and keep source-maintainer
launcher ownership separate from released product commands.

## Project-only install

If the project already exists in the universe and you only need the repo
operating layer:

```bash
yoke project install ~/path/to/checkout
```

That registers the checkout, seeds the project settings Yoke needs (the
`.yoke/` contract files, Claude's local allow list, status line and
auto-memory default, Cursor approvals), renders strategy docs and records what
it owns. The `yoke` skill, named agents and hooks install once per machine
during setup; docs and harness manifests ship inside the installed engine.

Check readiness: `yoke doctor run --install --project P`.
Checks cover machine/relay, hook version, unattended permissions, GitHub auth,
CLI sign-in, dashboard build, this session's hook delivery and foreign
residue. Each failure names its next step.
Intentional GitHub disablement is N/A; unknown evidence cannot pass.
Non-interactive setup shows and saves the result; machine-only runs omit project
checks. Installed hooks need a new harness session to prove actual delivery.
See [Doctor](../operations/doctor.md#doctor) for full checks.

Install leaves Git alone. It never stages, commits, fetches, pulls, moves a
branch, rewrites a remote or pushes, so it runs the same on any branch, on a
dirty tree and in a repository with no commits yet. A file Git already tracks
belongs to your project, and install never edits it. That includes a layer an
earlier install committed and your own `AGENTS.md` or `.claude/settings.json`.
The report lists those paths under `tracked_paths_preserved`.

Install writes everything else as untracked files and keeps them out of
`git status` through the clone's own `.git/info/exclude`: one `/.yoke/` line
covers the `.yoke` tree, and each file it creates elsewhere gets its own line.
It never writes a `.gitignore`. To share a `.yoke` file with your team, track
it with `git add -f`; Git keeps a tracked file visible. The install record, kept in the
repository's common Git directory (`.git/yoke/`), lists the files and lines
install added. `git clean -fdX` never deletes it, and the main checkout and its
linked worktrees share it. Rerunning install repairs the layer and retires
lines it no longer needs; uninstall removes exactly those lines and leaves the
exclude file byte for byte as it was before install. Lines you wrote yourself
are never touched. Lanes start from Git history, so they do not receive these
local files.

Run install from the main checkout. Because every worktree shares the one
record, install from a linked worktree refuses with
`project_install_linked_worktree` before changing anything and names the main
checkout to run it in. A CLI update never runs install for you: rerun
`yoke project install` in a checkout when you want it repaired.

Install never writes a credential helper into the checkout's Git config and
never changes its remote URL.

Yoke creates lanes under `.worktrees/` and adds `/.worktrees/` and
`/.claude/settings.local.json` to the clone's Git exclude file.
`yoke dev setup` adds neither entry. The Yoke source checkout already
ignores both paths.

Uninstall works the same way. It removes the untracked files it wrote (it
keeps any you edited and names them), its exclude lines and its registration.
It stages and commits nothing.

## Source-maintainer launcher

A source-maintainer launcher also runs the released `yoke-cli` uv tool by
default, using isolated Python so a checkout, active venv or PYTHONPATH cannot
change operator commands. Missing or source-bound tool installs refuse with
`released_cli_unavailable` or `released_cli_required`; rerun [the installer](install.md).
From the registered source main checkout, repair the launcher with
`python3 -m yoke_core.tools.install_yoke_launcher --repair`.
Use `yoke dev run -- <command>` for claimed-lane source checks. Operators can
explicitly choose source code for one command with
`YOKE_SOURCE_DEV=1 YOKE_HOME=/absolute/source/checkout yoke <command>`.
Do not export that opt-in for everyday fleet or steering commands.

## Related

- [Install and onboard](install.md)
- [Get started](index.md)
- [Remove Yoke](uninstall.md)
