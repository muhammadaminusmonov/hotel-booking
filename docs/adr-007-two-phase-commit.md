# ADR-007: A booking and its deposit commit together, with two-phase commit

- Status: Superseded by ADR-008
- Date: 2026-12-05
- Supersedes: nothing. Builds on ADR-003 (the booking rule) and ADR-005 (safe retry).

## Context

From P12b a booking takes a deposit of 120 EUR a night from the guest's account. The accounts live in
a second PostgreSQL - the payments database - which commits on its own. Committing the two one after
the other leaves a moment in which half the job is done: in Step 2 a crash in that moment left booking
R901 Confirmed with no payment and Omar's 500.00 untouched, and nothing anywhere recorded that the two
belonged together (`docs/two-databases.md`).

## Decision

In the order the coordinator (the app) does it:

1. The booking service takes the deposit through the Payments contract after the id and before the
   save. A guest who cannot pay gets 402 DepositDeclined; a payments database that does not answer
   (within a 2 s connect timeout) gets 503 NotBooked. Nothing is saved in either case.
2. A booking that took a deposit asks each database to promise:
   `PREPARE TRANSACTION 'booking-R<n>'` on the hotel database, `'payment-R<n>'` on payments.
3. A no from either side means abort: an `abort` row is written, everything that was asked is rolled
   back (`ROLLBACK PREPARED`), nothing is booked, and the guest gets 503 NotBooked.
4. Both said yes: the decision `commit` is written to the `decisions` table in its own short
   transaction, on the coordinator's own connection, before anybody is told.
5. `COMMIT PREPARED` on both, on the coordinator's own connections. Once the decision is written,
   nothing is undone: a COMMIT PREPARED that fails is finished later, by hand - never rolled back - and
   the guest is still told 201.

- A request that took no deposit (a cancel, a retry answered from its Idempotency-Key) commits on the
  hotel database alone.
- `max_prepared_transactions` is 10 on the hotel database, its replica and the payments database.
- The deposit is not given back when a guest cancels.

## Consequences

- No booking without its payment and no payment without its booking, through a crash: in Step 5 the
  app died between the phases and both halves were still there to finish.
- Every booking writes to disk five times instead of two. Measured with every write forced to disk:
  8 ms one after the other, 20 ms with two-phase commit, 12 ms more at the median
  (`docs/two-phase-cost.md`); with the databases in different cities, a network round trip more per
  write.
- The locks are held for the whole exchange: while a booking is prepared, nobody can book that room
  for those nights and nobody can spend that guest's money.
- If the app dies between the phases, those rows stay locked - no error, no timeout - until somebody
  finishes them from the decisions table. In Step 5 Omar's booking waited 10.6 s, blocked by `{0}`,
  until I ran COMMIT PREPARED by hand. There is no automatic recovery: somebody has to watch
  `pg_prepared_xacts` on both databases and finish every promise as the decisions table says.
- The confirmation email is queued before the commit, so a booking aborted at its last step can still
  have sent one. P12c's outbox fixes that.
- It works only because both databases are ours. A card company's system does not speak
  `PREPARE TRANSACTION`; for that the answer is a saga (L06.4, P12c).

## Rejected

- **One after the other.** The half-finished booking R901 of Step 2.
- **One database for both.** The cheapest correct answer, and the right one if the hotel could keep the
  money in its own database. Here the payments database stands for a separate system.
- **A saga** - commit each step, and undo by a compensating step when a later one fails. No locks are
  held across two systems, but the half-finished states are visible to others, and an undo can itself
  fail. L06.4, built in P12c.
