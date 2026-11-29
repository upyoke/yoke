# Codex on a dedicated Linux Test Machine

<!-- yoke:breadcrumbs -->
[Getting started](../../index.md) > [Command and technical reference](../../guide/reference/index.md) > [Verification](../index.md) > [Machine QA](index.md) > Codex on Linux
<!-- /yoke:breadcrumbs -->

Return to [Linux provisioning](linux-host-provisioning.md) after these checks.
Record each fixture adjustment, its operator approval and observed result in
the project's operating record. Approval for one machine covers that machine.

## Unattended posture

Use Yoke's setup permission pass after the operator approves the fixture's
unattended posture. Codex's required persisted values are
`approval_policy = "never"` and `sandbox_mode = "danger-full-access"`.

```text
yoke setup --help
yoke setup --agent
```

Follow the printed answers, reuse the approved connection, preserve the
project's GitHub choice and inspect Review before applying. The permission
pass always applies unattended posture to every detected harness.
If Review changes a harness outside the approved scope, stop and request
explicit approval for those additional changes.
Do not substitute a direct config edit or an internal Python helper.

Setup cannot continue under a permission hold: approve unattended posture
for every installed harness before applying. Preserve a saved agent setup's
choices and follow its printed recovery if those choices need to change.

After applying an approved plan, re-check the installed health result:

```text
yoke doctor run --install
```

Record the active harness's authentication, posture and hook/session results
separately. A registered machine or relay heartbeat does not prove a live hook
or one orientation. Keep unresolved readiness checks unresolved; another
harness's settings do not establish Codex readiness. Verify the actual CLI
build against installed discovery requirements, separately from its daemon.

An existing conversation can retain its earlier sandbox after setup changes
the persisted settings. Resume that same conversation with the already
approved posture, then verify its next actual turn context:

```text
codex resume --ask-for-approval never --sandbox danger-full-access SESSION_ID
```

Preserve the conversation, profile and sign-in. These flags require the same
fixture approval as the setup pass; they do not grant permission elsewhere.

## Embedded helper and AppArmor

Ubuntu24.04 restricts unprivileged user namespaces by default. Keep
`kernel.apparmor_restrict_unprivileged_userns=1`. If a harmless command in the
Codex session opened through the desktop fails before execution with
`bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted` or another
`bwrap` user-namespace denial, inspect fresh kernel audit events as
administrator before changing policy:

```text
sudo journalctl -k --since '10 minutes ago' --no-pager -g 'apparmor.*(bwrap|userns|codex)'
```

Read the bwrap executable path from the denied userns/capability event.
Codex can run an embedded helper under
`~/.codex/packages/app-server-daemon/releases/BUILD/codex-resources/bwrap`;
an npm frontend can use its package's embedded helper instead. PATH, the
frontend version or a system `bwrap` path does not identify the executed
helper. Install bubblewrap only if the actual required helper is missing.

For an operator-approved fixture repair, preserve the existing AppArmor file
and add an attachment only for the exact executable named by the audit.
Retain older exact attachments needed by other installed builds. For an
app-server helper, `/etc/apparmor.d/codex-bwrap` holds:

```text
abi <abi/4.0>,
include <tunables/global>
profile codex_bwrap "/home/user/.codex/packages/app-server-daemon/releases/INSTALLED_RELEASE/codex-resources/bwrap" flags=(unconfined) {
  userns,
  include if exists <local/codex-bwrap>
}
```

Replace the entire quoted path with the actual audited absolute executable;
`/home/user` and INSTALLED_RELEASE are placeholders, never a copied version.
Load with `sudo apparmor_parser -r /etc/apparmor.d/codex-bwrap`, then check:

```text
sysctl kernel.apparmor_restrict_unprivileged_userns
sudo aa-status
```

Require the global sysctl still 1 and `codex_bwrap` loaded. In the same
desktop-opened Codex session, request a harmless normal sandboxed pwd/printf
command. Require actual exit code 0 and output, then inspect fresh audit
events for renewed namespace/capability denial. Do not escalate the probe,
change Codex permissions, use a wildcard attachment, disable the global
sysctl, reset the host, or accept model text as execution proof. Re-audit the
helper path after Codex updates. A new denial or unavailable helper is a
provisioning blocker; stop and report it.

Record the audited path, before/after policy and real rerun result without
credentials. Preserve signed-in profiles; the machine's declared starting
state still governs reset and golden capture.
