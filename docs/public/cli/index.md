# CLI and config

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > CLI and config
<!-- /yoke:breadcrumbs -->

Read command help, select connections and open the web dashboard from your machine.

## CLI

Read help from the command catalog down to the operation before running it:

```bash
yoke --help
yoke project --help
yoke project create --help
```

Choose the category from root help, then the command from category help; use
that command’s help for its arguments and flags. [Help and replies](help.md)
owns the help-reading and output contract.

After install, `yoke` is on PATH and runs the installed product. A source-checkout
installation has its own launcher binding; changing directories does not select
a linked worktree's build. For pre-merge source development, use
`yoke dev run -- <command>` to resolve the claimed checkout and verify its
locked environment before running candidate code. Source runs use a disposable
machine-home snapshot before import probes; `--allow-real-machine-home` explicitly
permits real machine-home writes. Installed commands keep their normal home.

Common operators:

```bash
yoke status
yoke setup
yoke uninstall                 # full machine removal; choices and recovery: --help
yoke ui up
yoke items get PREFIX-N
yoke items get PREFIX-N body
yoke board rebuild --print-only
yoke doctor
```

Harness skills (`/yoke steer`, `/yoke idea`, …) call the same function-call
surface; CLI adapters are the operator/debug shape. Prefer
`yoke <subcommand> --help` for flags.

For one-record reads, use `yoke sessions get SESSION`, `yoke decision-requests
get REQUEST_ID`, `yoke items progress-log get PREFIX-N`, or `yoke qa artifact
get ARTIFACT_ID --requirement-id N`. The artifact `get` command returns metadata;
`yoke qa artifact read` retrieves evidence. `yoke projects environment list
--project P` lists one project's environments. `yoke qa requirement get` accepts
the id positionally or as `--requirement-id`; `yoke qa plan get` accepts an id
or project-local slug, positionally or as `--plan-id`. `yoke db read` schema
suggestions name the column storage type and label structured text columns.
`yoke items get` rejects unknown field names and prints its field catalog.
Common singular and plural guesses such as `claims work-claim`, `claims work
list`, and `qa methods` route to the registered read or claim commands. A
`say inbox` guess explains session-hook delivery and the `messages get` read.

### Model catalog revisions

The sourced model catalog lives in `model_reference_revisions` in the control
plane. `yoke models get --json` reads the revision effective now;
`--at UTC` reads the revision effective at a past or future time, and
`--revision-id REV` reads an immutable revision directly. `yoke models lookup
MODEL_ID` resolves one exact native selector or known alias against the active
catalog. Unknown research is explicit and never blocks a launch.

The catalog follows Yoke's shipped defaults: each `yoke update` (local) or
server release (self-hosted, hosted) appends the new build's catalog as a
`shipped` revision when it changed. Publishing your own catalog is an
override: its revisions are `operator`-sourced, later releases leave them in
place, and `yoke models get`, `lookup` and `revisions` report
`shipped_defaults_differ` while one is current. `yoke models follow-shipped`
(org admin) makes Yoke's shipped catalog current again.

To override, start `/yoke models`. It researches public primary sources,
validates changed records, then reviews a complete catalog JSON document
before publication:

```bash
yoke models get --json
yoke models validate --stdin --json < changed-record.json
yoke models diff --stdin --json < candidate-catalog.json
yoke models publish --stdin --expected-base REV --source-note 'source and check date' --json < candidate-catalog.json
yoke models revisions --json
yoke models follow-shipped --json
```

`diff` reports the latest revision ID, including a scheduled future revision;
start a new candidate from that revision so scheduled changes stay included.
Publication requires that exact `--expected-base` and an org admin actor. It
creates an immutable revision effective now by default; `--effective-at UTC`
schedules one for the future. A new revision cannot take effect before the
latest scheduled one. To recover, `yoke models restore REV --expected-base
CURRENT --source-note 'reason'` copies an older complete catalog into a new
operator revision. Research sources and check dates belong to the records, with
a publication source note for the review trail. Records hold facts only —
prices, published `reasoning_efforts` and `context_window_tokens`, successors.
`yoke models level-proposal` then proposes the level changes those facts imply;
after operator approval, `yoke settings unset levels` applies a proposal equal
to the shipped defaults and `yoke settings set levels` stores any other, which
stops the universe following future shipped defaults.

Session usage tokens remain stored in `harness_sessions.usage_totals`; its
observation clock uses fixed-six UTC or null. Dollar
cost is derived at read time from the catalog revision effective at that
session's initial `offered_at`, and the result names the revision. Later
publications leave earlier sessions' estimates stable. Native model
availability and each model's supported reasoning levels still come from
the surface API; which model a launch uses comes from the level options.

## Execution levels

`yoke settings get|set levels` reads and replaces the universe levels, and `yoke universe level-capacity get` reads what each can launch now and why ([execution levels](../agents/levels.md)).

## Key-value settings

`yoke settings list` shows each registered key's scope, value, source and meaning.
Use `--scope machine|project|org|universe` to narrow the list. Keys have unique
names across scopes; the key selects its authority. Project scope defaults to
the checkout; use `--project P` to select another project.

```text
yoke settings list --scope machine
yoke settings get max_worker_lanes
yoke settings set max_worker_lanes 12
yoke settings unset max_worker_lanes
yoke settings set levels - < /tmp/levels.json
```

Values use the declared type: strings are literal, integers and booleans use
JSON scalar syntax, and lists/objects use JSON. A value of `-` reads stdin.
Unknown keys name the closest match; invalid values name the type or range
and leave storage unchanged. Unset removes the override and follows defaults.
JSON reads carry the value in `result.value` (list rows in `result.settings`).

Machine settings stay in this computer's locked `settings` document. Project
writes require project admin; organization and universe writes require org
admin. `yoke machine access get|set` manages the registered machine's access
document. Structured capability documents, environment settings, surface policy,
execution instructions, UI preferences, connections and secrets retain their
own commands. Retention editing and project overrides of machine keys are
outside this catalog.

## Connections

A connection is how this machine reaches a universe:

- **local-postgres** — in-process against a local DB
- **https** — relay to Hosted beta (upyoke.com) or self-hosted API

`yoke status` shows which connection is active.

## Web dashboard

```bash
yoke ui up       # open self-host web dashboard, or start the local view detached
yoke ui          # same as `yoke ui status` — the self-host workbench, or running/stopped, without sign-in tokens
yoke ui down     # stop it
```

On a self-host connection, `yoke ui up` opens the server's own web dashboard:
company sign-in opens its URL; without OIDC, the API token gets a single-use
link valid for two minutes. Rerun to replace an expired link. On Local
(typically `http://127.0.0.1:8688`), it starts a machine daemon: closing the
terminal leaves it serving; macOS brings it back after reboot until `ui down`.
Sign-in links go straight to the browser and never appear in text or JSON;
self-host output names the server's origin, such as `https://localhost:8443`.
Agents and headless callers get a named browser reason, such as
`browser_display_unavailable`, and the recovery: run `yoke ui up` from your own
terminal on a machine with a display to sign in. Only a failed open exits 1;
`--no-browser` skips the browser quietly.

The view serves a database this machine holds — an unprotected local-postgres
connection — and names the environment that answered in the page footer.
Point it at a particular one by naming that env on the command:

```bash
YOKE_ENV=local-dev yoke ui up   # serve that universe; the daemon keeps the env
yoke env list                   # the connections this machine has
```

That is the recipe to use when rendering a view for review: the footer
label travels into a screenshot, so the capture says which universe
produced it. Any connection the server would answer from somewhere else
refuses at startup and names the env to switch to.

The URL carries a session token — treat it like a password. The token is
stable per machine, so the URL you bookmark keeps working across up/down
cycles. The server binds loopback only and refuses remote-facing hosts.

## Project-local `.yoke/`

Project install seeds the project's settings and policy files here; the
`yoke` skill, agents and these docs ship with the engine instead. Board markdown under `.yoke/BOARD.md`
is a generated view — do not hand-edit it as source of truth.

Project-scoped commands use your registered checkout or explicit project
selection. Outside a project, a missing selection returns `project_required`
and lists only projects you can access; permission, ambiguity and gate
refusals retain their actual reasons. Board rebuild requires a registered
checkout, even when only one is registered; pass `--repo-root PATH` from
elsewhere. Doctor's last report uses your checkout or `--project P`.
An unmapped git checkout is a `project_mapping_missing` warning in status;
a folder that is not a checkout, such as your home folder, reports none.

## Related

- [Machine config and native models](machine-config.md)

<!-- yoke:contents -->
- [Create a local universe](init.md) — Initialize this machine’s embedded universe and choose its connection.
- [Machine config and native models](machine-config.md) — Select configuration and inspect native model availability and unattended launches.
- [Help and replies](help.md) — Read focused command help and choose human or machine output.
- [HTTPS connection diagnostics](https-connection-diagnostics.md) — Diagnose API transport and connection failures.
- [Machine approval and authorization](machine-authorization.md) — Connect a machine and inspect actor approval and hosted handoff.
<!-- /yoke:contents -->
