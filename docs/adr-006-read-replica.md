# ADR-006: Reads that may be a moment old go to a replica

- Status: accepted
- Date: 2026-12-05
- Supersedes: nothing. Builds on ADR-002 (the search cache) and ADR-005 (safe retry).

## Context

Every read and every write of the hotel app goes to one PostgreSQL. Reads far outnumber writes:
every booking is preceded by searches, and every booking page gets refreshed. A second PostgreSQL
that copies the first (a replica) can take the reads - but it copies a moment later.

Measured on my laptop (`docs/replica-lag.md`): about 9 ms behind when nothing was happening, and
42-51 ms until the replica had the last row of a 200 000-row burst. A guest who books and refreshes
inside that moment is told her booking does not exist - reproduced with the replica's replay
paused: 201 for the booking, then 404 from the replica for the same reservation.

## Decision

Writes, and every read inside a write, go to the primary: the pre-check, the idempotency key and the
INSERT all run in the booking's transaction there, as before.

Reads that may be a moment old go to the replica:

| Read | No cookie, or an old one | Cookie younger than 5 s |
| --- | --- | --- |
| `GET /reservations/{id}` (booking page) | replica | primary |
| `GET /rooms/availability`, cache miss | replica | primary (and that answer is cached) |
| `GET /rooms/availability`, cache hit | Redis | Redis |
| Anything inside a booking or a cancel | primary, in its transaction | primary, in its transaction |

A booking (201) or a cancel (204) sets the cookie `hotel-wrote-at` with the time of the write. While
it is younger than 5 seconds (HOTEL_READ_YOUR_WRITES_SECONDS) that client's reads go to the primary.
5 s is about a hundred times the worst lag I measured.

If the replica is stopped, restarting or refusing connections, the read is asked again on the
primary. Every read answers with `Hotel-Read-From: primary` or `replica`.

The primary does not wait for the replica before it confirms a booking (asynchronous replication).

## Consequences

- The replica takes every read except those of guests who wrote in the last five seconds. A guest
  always sees her own booking and her own cancel on the device she made them from.
- Someone else may see the hotel up to the replica's lag behind. A search that misses the cache
  straight after a booking can read the replica before it has the booking, and put that answer in
  Redis, where it stays for the cache's 30 seconds. A guest who acts on it is refused with 409 by the
  primary's exclusion constraint, so the room is never sold twice - she is just told late. That cached
  answer reaches the guest who booked too, because her search asks Redis first even with the cookie.
  Her booking page is never cached, so it is always right.
- The promise belongs to the device. Maya on her laptop has no cookie and reads the replica like
  anybody else.
- Five seconds is a guess about the future: a replica that falls further behind (a long burst, a
  replica catching up after a restart) breaks the promise again.
- A replica that accepts the connection and then never answers is not detected; reads sent to it
  wait, and in Python those waiting reads hold threads the bookings also need. Limiting that wait is a
  timeout (L06.1); P12 does not add one.
- If the primary is lost, bookings the replica had not received yet are lost with it, though the
  guest was told they were made. A replica for reads does not protect bookings.

## Rejected

- **Every read on the primary.** Correct, and the replica does nothing.
- **Wait for the replica before confirming (`synchronous_commit = remote_apply`).** No read is ever
  stale, but every booking waits for a second machine, and while the replica is down no booking is
  confirmed at all. Step 5 showed it: Ali's booking got no answer for 10 s, and was then saved once
  the replica came back - without Ali being told.
- **Remember the guest's last write position (the LSN) and use the replica only once it has replayed
  that far.** Precise, with no window to guess, but it needs a question to the replica on every read
  and the position carried in the cookie. Worth it if five seconds turns out too long or too short.
