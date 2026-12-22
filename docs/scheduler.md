## Scheduled calls (opt in)

The default busy policy is reject. To allow persistent FIFO dispatch, add
a scheduler section to the private controller configuration (owner-only):

```json
{"scheduler":{"busy_policy":"queue","queue_max_size":10,
 "queue_ttl_seconds":900,"inter_call_delay_seconds":5}}
```

Both MCP call tools accept busy_policy (reject, queue or drop_if_busy) and
ttl_seconds. Only an operator-enabled queue accepts queue requests. Use
1–100 slots, a TTL of 1–3600 seconds (clients may shorten it) and a delay
of 1–300 seconds. Admission returns immediately in queue mode, even for
facetime_call. A queued result acknowledges storage only. Poll
facetime_call_status or facetime_call_wait (up to 45 seconds) with the
same request ID for controller stage and final connection and hangup evidence.
The operator can inspect facetime_queue, clear waiting jobs with clear=true,
or use facetime_call_cancel for one ID. Cancelling an active call requires
the existing verified transaction. A full queue rejects the new request.
Dropped jobs have a terminal state and never report successful delivery.

Use facetime-controller call --request-id ID "text" for the scheduled CLI.
Place --request-id first. It accepts the same TTS flags, --busy-policy and
--ttl-seconds. Unidentified legacy calls and dial-only maintenance commands
retain their direct, non-queueing controller lock. Use stable opaque IDs
without private information for all producers.

A single dispatcher claims one waiting job atomically after observing native
idle and visual quiescence. The controller repeats preflight under its call
lock. Unknown states pause dispatch. A lost claim or unverified hangup
requires manual reconciliation, never automatic replay. Use the existing
watchdog for crash/reboot recovery. Without the watchdog, another submission
is needed to restart a lost dispatcher. Waiting text is stored in owner-only
state until claim, cancellation or expiry. The watchdog also sweeps expired
jobs. Do not include that directory in exports. The dispatcher checks the
fixed recipient again before claim. Test on isolated state before enabling
the feature. Real locked/unlocked and external-call tests require consent.
