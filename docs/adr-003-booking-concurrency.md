# ADR-003: Protect the booking rule in the database

- Status: accepted
- Date: 2026-11-21
- Supersedes: nothing. Extends ADR-001 (the modular monolith) and ADR-002 (the cache).

## Context

The booking rule is: a room never has two Confirmed reservations covering the same night.
Until P09 it lived only in `BookingService.reserve`, which checks for an overlap and then saves.
With two requests at the same moment both read "no clash", both insert, both commit, and the room
is double-booked. `tools/race_http.py` reproduces it every run (R104 and R105 with one instance,
R106 and R107 with two), and `docs/interleaving.md` has the statement-by-statement trace.

The anomaly is write skew, so Repeatable Read does not stop it, and `SELECT ... FOR UPDATE` on
the reservations does not either: at check time there is no overlapping row to lock.

## Decision

Enforce the rule in PostgreSQL with a named exclusion constraint (in the running database and in
`db/init.sql`):

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE reservations
    ADD CONSTRAINT reservations_no_overlap
    EXCLUDE USING gist (
        room WITH =,
        daterange(check_in, check_out, '[)') WITH &&
    ) WHERE (status = 'Confirmed');
```

Keep the pre-check in `BookingService.reserve`: it answers the ordinary case with a readable
`409 Unavailable`. When the constraint fires, `PostgresReservationStore.save` recognises
`reservations_no_overlap`, raises `OverlapRejected`, and `BookingService` answers `Unavailable`,
so the guest gets the same 409 and never a database error. Any other integrity error (such as a
duplicate id) is re-raised as the real fault it is. Reservation ids come from the
`reservation_ids` sequence, not from counting rows, so the id can never be the thing that fails.

## Alternatives considered

**An in-process lock.** Correct with one instance and worthless with two: we started a second
instance on port 5081 and the double booking came back. Rejected, because `docs/capacity.md`
already plans for more than one instance.

**`SELECT ... FOR UPDATE` on a guard row.** One `room_booking_guard` row per room, locked at the
start of every booking. Correct, but measured: the losing session waited 0.91 s for a room it was
never going to get, and every booking for a room queues behind the one in front. It also needs a
guard row for every room forever, including rooms added later. Rejected here; it is the repair to
use when a rule is too complex for a constraint.

**Optimistic version checking.** The same guard row with a `version`, claimed with
`UPDATE ... WHERE version = <what I read>`. Correct, and nobody waited, but the loser did all its
work twice, every write path needs the retry loop (with a limit), and the rule still holds only in
code that remembers to do it. Rejected.

**Serializable isolation.** Correct with no schema change, but every transaction in the app would
have to handle serialization failures and retry. Too large a change for one rule.

## Consequences

- The rule is now true whichever code path writes a reservation: the app (one or two instances),
  a psql session (the direct `INSERT R999` was refused), or any future endpoint or job.
- A booking can fail with a constraint violation that the app must map to 409; two tests keep this
  true (the HTTP race test and the "save refuses without the pre-check" test).
- The constraint only covers a rule that lives inside the `reservations` table. A rule across tables
  would need one of the rejected repairs.
- Every reservation write also maintains a GiST index: slightly more expensive, and irrelevant at the
  load in `docs/capacity.md`.
- `db/init.sql` and the running database both had to change, because `init.sql` runs only once.
- The constraint could not be added while R7 already had two overlapping confirmed reservations.
  We had to cancel R107 first. Any constraint on live data will need the same clean-up step.

## When to revisit

- A second rule needs protecting that does not fit in one table.
- Bookings become frequent enough for the index writes to show up in a measurement.
- Reservations start being written by more than one service.
