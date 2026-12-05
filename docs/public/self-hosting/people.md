# People and machines on your server

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > People and machines
<!-- /yoke:breadcrumbs -->

Each engineer installs Yoke, then connects to your server:

```bash
curl -fsSL https://upyoke.com/install | sh
yoke connect https://yoke.internal
```

The connecting terminal shows a four-character **Match code**, such as `K7F2`.
On one of your machines already connected to this server, run:

```bash
yoke machines pending
yoke machines approve K7F2
```

Check the machine and code, and read the signed-in identity shown before the
decision: the new machine will act as that person. Approve only your own machine.
To refuse the request, run `yoke machines deny K7F2`. Codes accept either case.
The web dashboard offers the same personal decision under **Machines → Waiting for
approval**. Return to the connecting terminal for one-time credential delivery,
then run `yoke status`. An expired code or lost delivery requires a fresh connect.
When an agent runs an authorized setup, it verifies these details and approves
through the intended member's connected machine or signed-in browser.

`yoke machine …` manages machines already registered to the server, and
`yoke machines …` lists, approves and denies machines waiting to connect.

With company sign-in (OIDC), sign in on the web dashboard to approve your first
machine. The setup wizard's **A team server** option discovers that sign-in
method after you enter the server URL. To choose a local connection name, start
with `yoke setup --connect URL --env NAME`. Machine approval or an invite code
saves the connection as `NAME`, and the credential keeps the server's
organization identity. Use `yoke --env NAME status` to check the connection.

Without company sign-in, an organization admin invites a teammate by name:

```bash
yoke invite Ana --role operator
```

Copy the code now; it appears once, expires in 24 hours and works once. Send it
privately to Ana, who runs `yoke connect https://yoke.internal`, chooses
**Enter invite code**, and pastes it. The first-boot admin token remains the
bootstrap. With company sign-in, use `yoke invite ana@example.com` and ask Ana
to sign in with that verified email.

Use `yoke invites list` for the `code-N` or `email-N` reference. Revoke with
`yoke invites revoke REF`; replace a lost or expired code with
`yoke invites reissue code-N`, which keeps the same person. Email invitations
need revoke and a new invite. See
[Teammate invitations](../projects/teammate-invitations.md).

For an explicit token for your own identity, use your connected terminal:

```bash
yoke tokens create --name ci
yoke tokens list
yoke tokens revoke <token-id>
```

Copy the new token now; it is shown once. Lost it? List its ID, revoke it, and
create a new one. These commands need no project or harness session. Use the
token with `yoke connect https://yoke.internal --token-stdin` or `--token-file PATH`.
The token acts as you; it does not create a teammate or give them their own identity.
Profile → API tokens → **New token** offers the same creation and recovery.

A local universe runs only on its computer and cannot connect teammates or a
second machine. `yoke machines pending` explains this instead of showing an empty
list; set up a team server with `yoke self-host init` when you need shared access.
If a server predates the admission commands, connect with an explicit token
(`yoke connect <server> --token-stdin`) or ask its operator to upgrade.

HTTPS works for all servers. HTTP permits numeric loopback, private IPs in
10/8, 172.16/12, 192.168/16, 100.64/10 (Tailscale), fd00::/8 and `*.ts.net`.
For example, `yoke connect http://100.101.102.103:8765` reaches a server
initialized with `--listen 100.101.102.103`. Every private HTTP connection
warns that the machine token travels unencrypted: safe on Tailscale or a VPN;
use TLS on a shared LAN. Public HTTP stays refused; use HTTPS.
The connection is saved only after `/v1/health` and `/v1/auth/identity` pass.
See [Machine authorization](../cli/machine-authorization.md) for
expiry, retry, and single-use credential delivery.

## Restore admin access

The host stays connected after setup. If this machine loses its connection,
rerun `yoke setup` on the host and choose **Host a server here**: it finds the existing bundle, restarts it, and
reconnects with `secrets/first-boot-admin-token` without asking anything new.
If that credential is lost or revoked, the first-boot and recovery bootstrap
is available on the server host:

```bash
docker compose exec --user yoke core python3 -m yoke_core.domain.api_tokens_cli bootstrap-admin --actor-name "Your name" --name recovery
```

Save the one-time token and reconnect with `yoke connect <server> --token-stdin`.
Once connected, use the personal token controls above to revoke the
lost token and manage your own tokens.
