# The machine reports a session whose native process it can prove is gone

Decision recorded 2026-08-27. Record ownership between relays added 2026-11-30.

The holdings boundary was refined by
[`relay-process-death-respects-session-holdings.md`](relay-process-death-respects-session-holdings.md),
and the staleness precondition by
[`launch-named-process-death-needs-no-ttl.md`](launch-named-process-death-needs-no-ttl.md).

## Decision

Each poll cycle, a relay scans the machine's session process records and
reports to its control plane every session whose recorded pid is no longer
the recorded process, except a session whose launch handle or custody record
[belongs to a sibling relay, or whose owner cannot be
checked](#relays-on-one-machine-share-records). The control plane applies a report only when
the session belongs to the reporting machine and sits in a project that
relay is authorized for. A report naming the launch the machine started
applies immediately; one resting on a hook-written anchor alone still waits
for the short stale TTL. It ends a settled session through `end_session`
with `end_reason="process_verified_dead"`. A session with any current
holding returns `claims_held`, records the observation, and stays live.

A session with no local record at all proves nothing and is never
reported. The stale-session cleanup sweep remains the backstop for
everything this path cannot demonstrate.

## Why

A session row reads `active` until its heartbeat ages past the stale TTL,
then `stale` until the cleanup sweep reaches it. For a native that
actually died, both readings are wrong in a way that costs real work:

- `stale` maps to the `message_idle` wake operation, which injects into a
  live process. There is no process, so every wake for that session fails
  and re-fails until the sweep's much longer holdings TTL expires.
- The row can keep holding work while no native process can answer a wake,
  so the fleet needs an explicit operator-facing observation.

The observed instance: a cursor worker process died at 12:46Z and its row
stayed running, holding claims, for hours.

The control plane cannot distinguish a long-thinking agent from a dead one
— quiet looks identical either way, which is exactly why the TTL exists.
The machine that started the native does not have to guess. It already
kept the pid, in records written for other reasons, and comparing that pid
against the live process table is cheap. For an empty ghost, ending the row
makes a later wake a fresh native resume. For a holder, recording the fact
without releasing authority lets the operator terminate deliberately or
lets the holdings TTL settle abandonment.

## The evidence rule

Two record families name a session's process, both already written:

- the launch handle (`session-native-handles/<launch-id>.json`) written when
  a launched native registers, so termination can still reach a process that
  containment has released. It lives in the machine cache, resolved by one
  function every writer and reader calls, because the hook that writes it runs
  inside the launched session and knows nothing about which relay instance
  started it, while a relay's own state directory is keyed by the control-plane
  connection it serves. Composing that directory from whichever root each
  caller passed put writer and reader in different places, and a launched
  native's exit and usage went unreported;
- the process-anchor registry (`session-anchors/<anchor-pid>.json`) the
  hooks write for ambient identity.

A record testifies only against itself: the recorded pid must still be the
recorded process, compared by start time so a reused pid reads as gone
rather than as alive. A session is reported only when it has at least one
record and every one of them is dead. An anchor marked
`shared_by_multiple_sessions` is skipped — a pid that cannot name one
session cannot testify about one session's death either.

## Local records follow the control-plane outcome

A record whose process is gone is spent once the control plane accounts for
it: IDs returned in `ended`, and IDs whose `skipped[].status` means this
machine will never usefully re-report the same record (already ended by
another path, unauthorized, not found), both have their records pruned. A
`claims_held`/`parked`/`awaiting_seat_reply` response retains the records
and is re-reported; after that retention lifts, a later report can end the
empty ghost. A refused report also prunes nothing, so a server that starts
serving this function later still hears about every death observed while it
could not.

One poll can observe more deaths than one request may carry. The liveness
request caps each collection, and an over-long collection fails validation as
a whole request — the server answers `payload_invalid` and hears about none of
the deaths, not merely the ones past the cap. A machine that has accumulated
more records than the cap would therefore report nothing at all, every poll,
until someone noticed. The sender splits a poll at the same limit the contract
declares (`RELAY_REPORT_COLLECTION_LIMIT`), stopping at the first refusal
because whatever refused one request will usually refuse the next. Nothing is
trimmed to fit: a batch that never left keeps its records exactly as a refused
one does, and the next ordinary poll reports them again. The same split covers
the launch deaths reported through the same request, whose custody records are
likewise released only for a batch the control plane actually received.

## Relays on one machine share records

A machine runs one relay per connection. They share custody records, launch
handles and anchors, and report the same relay id. A "not found" answer is
final only from the server that created the attempt, launch or session: acting
on another server's answer deleted records before their owner could report the
exit, so the next message waited out the hook route instead of waking the
session on the next poll.

Each capture is written under the state folder of the relay that started the
native, so a record's `capture_path` names its owner. Resume settlement, launch
reports and session reports skip a record whose capture is in a sibling's
`native-diagnostics` folder, before reporting. A session with any such custody
record or handle is skipped whole, so a shared anchor cannot end it either.
Missing, legacy and unrecognized paths are handled by whichever relay reads
them. Duplicate-wake checks and containment still read every record.

When a relay cannot check the owner, including when it cannot find its own
state folder, it keeps the record, logs `relay_record_owner_unchecked` and
continues the poll. Spending another relay's record loses it for good.

- An anchor does not name its owner, so a session known only by its anchor is
  still open to every relay.
- A relay build without this check can still delete a sibling's records.
- The folder name comes from the config path and connection name, and siblings
  share one home. After any of these changes, including a linked home, or while
  a relay is removed, revoked or cannot connect, its old records can get stuck
  and sessions with them can go unreported. Some normal sign-ins save the same
  server under a new connection name, so this can happen with one server. No
  relay takes over those records. `yoke connect` can repair revoked access, but
  that does not always restart the relay.

## Why the report is not authority

The relay says what it observed; the control plane decides. Machine
ownership, project authorization, the staleness precondition on an
anchor-only report, and the complete shared holdings projection all run
server-side. A relay cannot end a session it does not run, one in a project
it does not serve, or one that still holds authority. A session that fails any
check comes back with a named status rather than silence, because a silent
no-op here is indistinguishable from the ghost this path exists to remove.

## Rollout

`session_control.relay.liveness` is a new registered function. A relay
running ahead of its control plane gets the typed `function_version_skew`
answer, logs it, and keeps polling: the sweep degrades to the TTL behavior
that existed before this path, and nothing else in the cycle is affected.

## Alternatives considered

**Extending the relay claim payload instead of adding a function.** The
claim request forbids extra fields, so a newer relay's claim would be
refused outright by an older server — the poll loop itself would stop,
which is a far worse failure than a skipped liveness sweep.

**Having the server tell the relay which sessions to check.** The relay
does not need to be told: the records are its own, and reporting from a
local scan keeps the whole exchange to one dispatch that happens only when
there is something to report.

## Related

Delivery reads every current verified exit, including a clean native exit
while parked or waiting for landing. Such an exit is expected and remains
quiet in alarm views, but it leaves no hook route for the next message.
Later session activity still retires the observation. An open tool-call row
left by the exited native is an orphan, not evidence of a running turn;
the machine's existing native custody check remains the final guard against
starting two turns on the same conversation.

Messages use the existing stopped-session vendor resume with the stored
native identity and wake instruction. The per-recipient attempt budget and
cooldown bound retries. A terminal refusal, unavailable route, or exhausted
budget produces one role-addressed notice per failure for the covering
steering seat, naming the original envelope, target session, diagnosed
reason, and recovery reads. The original receipt remains available for
recovery, and an absent seat parks the notice for its successor. Failure
notices never generate further failure notices.

A dead process is the easy half. The same relay poll also handles a session
that is unmistakably alive and will still never speak again, because the
model provider ended its turn:
[`codex-error-terminal-turn-wake.md`](codex-error-terminal-turn-wake.md)
covers reading that from the session's own turn record, and
[`vendor-stopped-session-resume.md`](vendor-stopped-session-resume.md)
covers what the relay then does about it.
