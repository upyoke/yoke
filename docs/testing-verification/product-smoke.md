# Manual product smoke on Linux, macOS and Windows

Internal: for maintainers of the Yoke source repository.

For signed-in native Claude, Codex and Cursor sessions on persistent test
machines, use [Real harness Machine QA](real-harness.md). That manual plan
complements the disposable-runner hook replay below.

The Yoke project plan `product-smoke` has one `command-ci` case bound to
`product-smoke.yml`. Its manually dispatched matrix runs on four
GitHub-hosted disposable runners. Nothing schedules it or attaches it to
changes, pull requests, merges, or deployment gates.

The jobs declare Ubuntu 24.04 x86_64 (`ubuntu-24.04`), Ubuntu 24.04 arm64
(`ubuntu-24.04-arm`), macOS 26 arm64 (`macos-latest`), and Windows Server 2025
x86_64 (`windows-2025`). Every job runs the same stages with the same
assertions: install, status, onboard, hooks, dev-setup and source-tests
(`runtime/api/tools/product_runner_stages.py`). The full Windows and macOS suites are also
[on demand](multi-os-suite.md); neither adds a per-PR Windows check. Linux pins the
[supported CI release](ci-shards.md). Available images are listed in
[GitHub's runner image catalog](https://github.com/actions/runner-images) and
[ARM runner catalog](https://github.com/actions/partner-runner-images). Linux's
`aarch64` machine name is reported as `arm64` to match the matrix declaration.
The smoke verifies the actual OS and architecture first; a label migration
refuses with `runner_identity_mismatch` until its declaration is reviewed.

The Ubuntu job removes one Chromium library package from its disposable runner
before onboarding. It then runs the whole smoke through
`runtime/api/tools/product_runner_linux_account.py` as a throwaway OS account
with passwordless sudo, from a copy of the checkout that account owns, inside a
real PAM login session (`systemd-run -p PAMName=login`, Linger=no). That
session's systemd user manager supplies `XDG_RUNTIME_DIR` and
`DBUS_SESSION_BUS_ADDRESS`; the smoke keeps the account's real home and passes
only those two variables to its commands, so the relay installs its user unit
where that manager looks. It refuses with a named `smoke_account_*` reason when
the home, bus, user manager or Linger=no cannot be proven. Afterwards the
launcher hands the evidence back to the runner account and deletes the account.
Local Linux runs and macOS keep a scratch home. It then requires captured proof that onboarding installed
missing libraries through passwordless sudo and validated them afterwards;
"already present" cannot pass this branch check. The fixture never runs on the
operator machine. macOS retains its ordinary browser setup path.

Each job builds and installs the tree's product wheels into a fresh environment.
Every job then onboards a Git project non-interactively into a fresh local universe with GitHub
adoption disabled, and replays native SessionStart and allowed/denied shell
payloads through the exact commands in its installed `.claude/settings.json`,
`.codex/hooks.json`, and `.cursor/hooks.json`, each in the shell its harness
runs hooks in (`/bin/sh`; on Windows the manifest's `windows_hook_shell`: Git
Bash for Claude Code, cmd for Codex, Windows PowerShell for Cursor). The proposed denied command is
never executed. It creates a disposable untracked file so the denied
`git clean -fd` probe threatens real state the guard must preserve. It asserts
a stored session with the correct executor and canonical workspace path,
registered the way each harness really registers: Codex startup carries no
transcript, so the replay asserts SessionStart registered nothing, saves the
thread under the scratch HOME's `~/.codex/sessions/`, and asserts the first
UserPromptSubmit registered exactly one session (captures
`codex-start-unregistered` and `codex-registration`). It also asserts
the harness's denial wire format and affirmative allow/deny evaluation receipts
from nonempty chains without timeouts. A zero CLI exit alone cannot pass.
Claude denial uses exit 2 with the blocking reason on stderr; Codex and Cursor
return their structured denial decisions on stdout. On Windows the replay runs
the command each harness runs there: Codex's `commandWindows`, and the encoded
PowerShell `command` for Claude and Cursor.
Missing diagnostic telemetry means insufficient proof, not proof of a product
fault. It then runs `yoke dev setup --editable-install` and a small
`yoke watch pytest --local` subset through `uv run --frozen` in the source
environment. The product test cluster resolves already-installed embedded
Postgres binaries, falling back to system PATH when none are installed. The
pytest wrapper preserves executable access when it isolates machine config. The
smoke uses a short disposable socket root, retains failed watcher/server
captures, and stops that test cluster. Cleanup stops the resident hook evaluator and
uninstalls the disposable local relay on every OS before stopping the local
cluster and removing its scratch directory. Each cleanup step runs even when an
earlier one fails, and none can replace the primary failure.

Run through `qa.plan_execution.begin` using the standalone adapter:

```text
yoke watch qa-plan -- --plan product-smoke --project P --checkout-path /absolute/clean/checkout --expected-branch PUBLISHED_REF --expected-sha FULL_SHA
```

Read `yoke qa plan run --help` before choosing source bindings or continuation.
The published ref must already name that exact commit. The runner records one
standalone execution, frozen case, CI run URL, actual head SHA, and conclusion;
all four jobs must pass for the case to pass. It publishes no lane and changes no
item or deployment gate. GitHub registers a new dispatch workflow from the
default branch, so its first real run follows its merge there.

Every failure names its step and capture file, including malformed JSON,
command startup errors, and hook assertions. Onboarding's initialization
diagnostics go to stderr so its `--json` stdout remains one JSON document.
Local relay discovery preserves a virtualenv interpreter's directory when
finding its installed `yoke` console script, even when Python is a symlink.
Fresh local setup records the actor returned by universe birth after writing
the local connection, so every installed harness can register against it.

Read `yoke qa plan get product-smoke --project P --full` for the saved case
and evidence. Each job uploads `product-smoke-evidence`: `report.json`, session
and evaluation reads, exact command captures, and failure diagnostics.
No hosted Yoke token, harness account, provider secret, or preinstalled relay
supervisor is needed by the smoke jobs. Onboarding installs its own local
relay: under launchd on macOS, under the disposable account's systemd user
manager on Linux, and as a per-user Task Scheduler task on Windows. Harness login happens only when refreshing fixtures.
Self-host bring-up and relay supervision are separate checks.

## Refresh native recordings

Yoke source repo only: the corpus in `tests/fixtures/harness-sessions/` records native hook stdin,
its harness version, and the harmless one-line prompt. Refresh it when a
harness minimum version changes or a native payload shape changes.
Use an operator-authorized test account on a registered test host and hold
its `QA_HOST:<machine>` coordination claim. A refused acquire joins the host's
waiting line; the holder's release wakes you to rerun the same acquire.

```text
yoke dev run -- python3 runtime/api/tools/native_hook_capture.py --test-machine TEST_MACHINE --harness claude --output tests/fixtures/harness-sessions/claude.json # Yoke source repo only
```

Repeat for `codex` and `cursor`, then release the host claim. The helper copies
locally authored recorder code to an isolated remote scratch Git project and
opens exactly one native session. Its recorder allows a harmless shell call
and denies the second call; it does not execute the denied command. For Codex
it also records the first UserPromptSubmit. Codex trusts
only the two known recorder handlers for that invocation using the existing
hook hash implementation. No sandbox/permission bypass flags are used.

Authentication and GUI-session prerequisites come from the
Machine QA [macOS provisioning procedure](../public/verification/test-machines/macos-host-provisioning.md).
The recorder's `--gui-session` option selects that already prepared context.

Review the redacted recordings before committing: session/conversation/tool ids,
machine/account ids, paths, and account-bound data must not remain. The replay
substitutes fresh session identities, disposable workspace/transcript paths,
and probe commands while preserving native wire structure and other fields.
Absent transcript paths stay absent; present transcript filenames match the fresh session.
If authentication is unavailable, follow that procedure's human gate;
recording never enters or extracts credentials.
