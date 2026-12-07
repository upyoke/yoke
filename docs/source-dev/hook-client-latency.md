# Hook client latency

The hook command takes a short path through `yoke_cli.main` to the local
resident. Keep its imports separate from the command catalog, HTTP transport,
fallback evaluator and Stop safety bookkeeping. The resident owns the existing
HTTP connection pool; a normal warm hook reuses TLS connections. The hosted
edge closes a connection after between 65 and 90 seconds idle, so for ten
minutes after a hook the resident sends a public health read on the pool every
40 seconds when nothing else used it. That read runs on its own thread and
never on a hook's path. It keeps only the server connection open; it is not
hook activity, so the resident still retires at idle. Keeping the resident
process itself alive is the standing relay's job on native Windows
(`yoke_cli.hook_resident_keepwarm`, described in [hooks](../hooks.md)).
Configuration and credentials are read for the caller
on every hook, so updates and different machine homes stay visible. Work
derived from an unchanged config is reused: relay validation per distinct
config and environment, and the unknown-key scan per file stamp.

Wheel ownership comes from the distribution's RECORD manifest, read straight
from its `.dist-info` folder in `sys.path` order; neither wheel nor source
hooks load `importlib.metadata`, `email` or `packaging`. Match the module's
path before resolving its physical location; do not resolve every other file
in the manifest. The check still refuses an unrecorded module or an import
outside the owning distribution. Fallback client-wall reporting loads its
machine config and transport only when it reports; only Stop loads its
circuit breaker.

## Resident observations

Profile `evaluate_inprocess` inside the resident's caller process context as
well as the short-lived command. Include real fact collection and inspect
subprocess calls, registry writes and transcript discovery. A mocked HTTP
answer separates client work from network time; it does not prove the
Production gap. Exercise concurrent calls and both missing and saved
transcripts, and preserve which discovery or ancestor selection was mocked.

Profile with a new parent process for every hook, as Production has: the
launcher spawns a fresh parent per hook, so a cache keyed by the parent never
hits there. Feed each concurrent client its payload at once, and record the
resident's per-evaluation CPU time; the resident shares one interpreter lock,
so CPU work from concurrent sessions queues.

A one-process fact such as a start token or executable name reads only that
PID through `platform_process.process_info`, and anchor and harness-family
walks read only the hook process and its ancestors through
`process_ancestry.ancestry_table`. Never snapshot the whole process table on
the hook path: it reads every process's command line and memory, and cost
about 50-100ms of CPU per hook.

Other machine-wide work is reused while its inputs are unchanged. The usage
watermark directory is swept at most hourly per process. A resumed session
refreshes its descendant process tree at most every 5 seconds and stamps
activity on every hook. Write-target facts reuse `git rev-parse` per checkout
and `git worktree list` until Git's `worktrees` metadata changes, so a lane
added or removed is seen on the next hook. Each path's `git check-ignore`
answer is reused while every input Git reads keeps its stamp: the index,
`info/exclude`, the configuration files, the global excludes file, each
`.gitignore` from the checkout root down, the `GIT_` environment and whether
the path is a directory. Rule and configuration files are stamped by content,
because an in-place rewrite inside one coarse file-clock tick keeps their size
and modification time; the index, which Git replaces by rename, is stamped by
inode, size and modification time. An answer is cached only when those stamps
are unchanged across the Git call.

Claude keeps its per-session ambient anchor walk, including its shared-host
boundary. Other surfaces without liveness process names skip that walk.
A failed named lookup also stops there; passing an absent anchor to the
shared registry would trigger a second, generic ancestry walk. Ancestry is
cached for two seconds under the caller parent's PID, start token, surface
names and walk mode. Recheck the parent's start token and any cached anchor's live
start token on reuse. Registry tenancy is always reread: a clean unchanged
record needs no write, while a changed transcript or contending session still
updates the record and runs the existing fail-closed checks.

Concurrent hooks share fleet process listings and Codex transcript path
discovery for at most two seconds. Failed listings prove nothing and are not
cached. Transcript caches include the roots and thread id, are bounded, and
never cache transcript contents or per-turn model/usage facts. Newly created
or moved transcripts become discoverable at the next refresh. Function calls
made during resident evaluation, including contender liveness, use that
request's existing HTTP pool; the context is isolated between threads and
cleared even when evaluation raises. HTTP status and redirect checks still
apply.

## Measure the command

From a claimed lane, capture imports once:

```sh
yoke dev run -- python3 -X importtime -c \
  'import yoke_cli.main; import yoke_cli.commands.adapters.hooks; import yoke_cli.hook_resident_client' \
  2> /tmp/hook-importtime.txt
```

Time the actual `yoke hook evaluate` command with a representative recorded
payload, the correct harness environment and an isolated machine home. Preserve
the output and exit code. Separate cold resident startup from warm calls, and
include the immutable CLI launcher's version/ownership check when measuring
installed clients. Do not treat a source checkout or a mocked socket as proof
of installed client performance. The entry-import regression test lists the
heavy dependencies that must stay out of the short-lived hook process, and
probes a synthetic wheel layout so the packaged binding read is covered too.

## Production acceptance

Use the existing client-wall reports and `yoke sessions hook-overhead` to
inspect coverage and the harness/surface mix. The latter reports evaluator
time; its remainder is not the same as client time minus server wall time.
For that comparison, inspect paired `client_wall_ms` and `server_wall_ms`
from `HookDispatchTelemetry` with bounded `yoke events query` reads or a
diagnostic `yoke db read` aggregation. Add no telemetry for this measurement.

Confirm client update evidence first: a server release does not update already
installed clients. Measure three consecutive complete UTC days after client
adoption, requiring each day's median paired gap to be below 150ms. Report
sample counts, missing timing coverage, and harness/surface mix. Never average
hourly medians, substitute evaluator duration for server wall time, or count a
partial day. Missing observations leave acceptance pending; an observed gap at
or above the threshold requires more client work. Retain the post-deploy QA
obligation until this evidence passes.
