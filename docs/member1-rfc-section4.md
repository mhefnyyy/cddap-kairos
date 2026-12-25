# KAIROS/1 — Phase 2 protocol/server amendment
Mohamed Ahmed Adel El Etribby — 24P0366 — Member 1

This amendment is for integration with the team's existing Mini-RFC. It does not replace the other members' sections.

## Section 3 amendment — wire format

All message types retain their existing numeric codes. Header format remains `!BBBBHQH` (16 bytes, big-endian). Fletcher-16 is computed over the header with the checksum field zeroed and the entire body. The high nibble of byte 1 is the version (1); the low nibble is the message type. Timestamps use microseconds. Body fields are fixed-size and network byte order. The largest application datagram is 57 bytes, within the 256-byte limit.

| Type (code) | Body format | Fields in wire order | Total bytes |
|---|---|---|---:|
| HELLO (0) | `!H` | requested sync interval (ms) | 18 |
| WELCOME (1) | `!BHHQQ` | assigned node ID, interval (ms), minimum lead (ms), server epoch, echoed HELLO send time | 37 |
| SYNC_REQ (2) | `!Q` | epoch; T1 is in the header | 24 |
| SYNC_RESP (3) | `!QQQ` | echoed T1, T2, epoch; T3 is in header | 40 |
| EXECUTE_AT (4) | `!HBQHQ` | command ID, action enum, target server time, lead (ms), epoch | 37 |
| ACTION_CONFIRM (5) | `!HBqqqIHQ` | command ID, status enum, local execution/late arrival time, corrected time, signed offset, RTT (µs), RTT jitter (µs), epoch | 57 |
| BYE (6) | `!BQ` | reason, epoch | 25 |

The server generates an unsigned random 64-bit epoch at startup. All messages after registration carry it. HELLO does not carry a session ID because it is the request to establish a session. WELCOME echoes the actual HELLO timestamp to associate a response with the outstanding registration attempt. Flag bit 3 (`0x08`, SYNC_READY) reports that the client has reached its configured synchronization sample count and has a recent valid synchronization sample. Bits 0–2 retain their existing meanings.

**Compatibility:** the Phase 2 endpoints must be deployed together; Phase 1 body formats are incompatible even though the project retains the KAIROS/1 version label and header structure. The checksum and epoch are not cryptographic authentication.

## Section 4 — Communication procedures

### 4.1 Session start and registration
1. The client sends HELLO with header node ID 0, a timestamp, and its requested interval. It retries at most the configured number of attempts (default 20; 500 ms per attempt).
2. The server validates the packet, assigns an available nonzero node ID, records the source IP/port, and returns WELCOME containing the accepted interval, minimum lead time, epoch, and echoed HELLO timestamp. Retransmission by the same address receives the same assigned ID; the server never wraps the ID counter to 0. The server bounds registration by the configured join timeout and client count.
3. The client accepts only a WELCOME from its configured server endpoint (header node ID 0) matching the most recent HELLO. It records the epoch and begins clock synchronization. A fresh HELLO clears server-side readiness; older reordered HELLOs do not reset newer synchronization state.
4. The client periodically sends SYNC_REQ with the registered node ID and epoch. The server validates both and answers with SYNC_RESP. The client matches the echoed T1 against a pending probe and rejects unmatched or invalid samples. The existing RTT-weighted rolling offset filter remains in use.
5. The client signals SYNC_READY in subsequent requests only after reaching its required sample count (the full filter window, normally 8, unless --min-sync-samples is explicitly configured) and receiving a valid response recently. Freshness is max(3 seconds, five synchronization intervals). The server retains the original initial warm-up as a minimum observation period, but also waits for the required number of fresh ready clients before each command. It stops issuing new commands if readiness cannot be established within the configured timeout.

### 4.2 Normal data exchange
1. For each command, the server chooses the original lead time (300–1000 ms, default 500), computes the absolute target with its clock, assigns a unique 16-bit command ID within the epoch, and records the set of registered, ready recipient node IDs.
2. It transmits one EXECUTE_AT datagram to each recipient. The client checks the source, epoch, readiness, minimum lead, and duplicate command ID before using the existing deadline heap. Commands whose corrected local deadline has already passed are not executed.
3. A client reports EXECUTED with actual local and corrected execution timestamps, or LATE_DROPPED with arrival timing. Repeat deliveries produce a DUPLICATE notice without a second execution. Duplicate identity is scoped to the server epoch: reconnecting to that epoch preserves command history, while a new epoch resets it.
4. The server accepts confirmations only from the registered address and node, for the current epoch, a known command, an expected recipient, and before the confirmation expiry. Executed time must be consistent with the reported offset. The first valid terminal outcome for that client/command is retained.

### 4.3 Errors, expiry and recovery
- Unknown versions/types, invalid lengths, checksum mismatches, invalid enum values, invalid registration fields and leads outside 300–1000 ms are rejected. Invalid address/node pairings, old epochs and unexpected message directions are rejected or ignored. Reasons are recorded in packet logs where applicable.
- Missing synchronization responses cause freshness to expire. The client suspends execution, clears queued work and pending synchronization, resets the filter, and re-registers. Once a new epoch has been accepted, old-session commands, sync responses, confirmations and BYE messages cannot affect it.
- Terminal outcomes are tracked independently for each expected recipient: executed; explicitly late-dropped; or unknown (no valid terminal confirmation before expiry). A duplicate notice is diagnostic only, not evidence of execution, and never overwrites a terminal outcome.
- The confirmation expiry is target plus 1 second measured against the server's monotonic clock. No command retransmission is used: a missing confirmation cannot distinguish a lost command, a lost reply, a disconnected peer or other failure. Never execute an expired command to recover a loss. This is not exactly-once delivery over UDP.
- Divergence is the range of corrected execution timestamps from valid successful confirmations, only defined for at least two such timestamps. An incomplete command cannot pass baseline acceptance. `commands.csv` adds expected count, unknown count and unknown node IDs; `summary.json` adds actual commands issued, unknown outcome count and epoch. Existing columns and analysis inputs are preserved.

### 4.4 Shutdown
After issuing commands, the server drains pending traffic through the maximum remaining lead plus the one-second confirmation grace period. It sends BYE carrying the epoch to each remaining client and generates its report. A client receiving a valid BYE stops both threads and closes its socket and log files; its own BYE removes its server-side registration. Invalid or stale BYE packets do not remove valid registrations.

### 4.5 Limits and integration
UDP is connectionless; abrupt server death is discovered only after synchronization freshness expires, not instantaneously. Epoch checking separates accepted sessions but is not an authentication scheme or protection against deliberate forgery. Timestamp ordering assumes clocks are not stepped backward during an active session. The RWO estimator is retained; the integrated Member 3 scheduler uses a monotonic deadline and the same offset snapshot for scheduling and confirmation, with a final session/readiness guard. OS scheduling overshoot remains a measurement limitation. Unsuccessful baseline timing runs must remain in the evidence. The team should integrate this amendment and use one agreed body-layout version.
