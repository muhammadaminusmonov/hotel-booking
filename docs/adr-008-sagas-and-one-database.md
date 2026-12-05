# ADR-008: Which of the hotel's jobs are sagas, and which stay inside one database

- Status: accepted
- Date: 2026-12-05
- Supersedes: ADR-007 (two-phase commit). Builds on ADR-003 (the booking rule) and ADR-005 (safe retry).

## Context

From P12c the deposit is taken by a card company, not by a payments database we run. It commits every
charge and refund immediately, offers two calls (charge, refund), each with a request id the hotel
chooses, and will never hold a transaction open for us. ADR-007's two-phase commit needs every
participant to accept `PREPARE TRANSACTION`, so it cannot include the card company.

Step 1 showed a second gap: the app was killed after Maya's booking committed, and her confirmation
email was lost for good, because the only record that it was owed was a queue in memory.

## Decision

| Job | Decided | How |
|---|---|---|
| A room is never sold twice | Inside one database | The exclusion constraint; a Pending reservation holds the room too. |
| A booking and its deposit | A saga, run by the app | Hold (Pending), charge `c-R<n>`, confirm; progress kept in `saga_runs`. |
| The confirmation email | The outbox | A row written in the confirm step's transaction; a relay publishes it, the email service sends it. |
| A cancel | Inside one database | One status change; the deposit is not returned (ADR-007's rule, kept). |
| The special request | Version vectors | One counter per device; a clash is kept for the front desk, never settled by a clock. |

- Each saga step changes one system and records its progress in the same hotel transaction, checking
  the run is still in the state it expects first. The request id for a step is made once and resent
  unchanged on every retry, so the card company answers a repeat from its own record.
- When a later step fails, the transaction that decides "not booked" also cancels the reservation and
  frees the Idempotency-Key. The refund `r-R<n>` follows; the run ends `compensated`, or `stuck` when the
  card company refuses the refund.
- Runs nobody is driving are listed by one query, the in-tray, to be read by a person every day:
  `SELECT * FROM saga_runs WHERE state NOT IN ('done', 'compensated')`.
- At start-up, before taking requests, the app drives every unfinished run on from where it stopped.
- The relay publishes a note first and marks it sent second; the email service records each note id
  and skips one it has seen. A note may be delivered twice, but is handled once.

## Consequences

- A booking is visibly half-made while its saga runs (Pending). Every "is this room free?" query must
  count Pending as taken.
- A guest's statement can show a charge and a refund for a booking that was never confirmed.
- A stuck run needs a person: in Step 4 Nora was owed 240 EUR and nothing automatic could repay her.
- Recovery runs only at start-up. A refund that failed because the card company was unreachable waits
  until the next restart; a real orchestrator would also retry on a timer.
- The outbox and emails tables grow with every booking and nothing cleans them. An emails row must be
  kept longer than any repeat of its note could arrive, or duplicate emails come back.
- The broker is a second Redis that writes to disk on every note. If it is down, emails wait; bookings
  do not.
- HOTEL_QUEUE_CAPACITY and HOTEL_WORKERS are no longer used, and the notification counters on
  GET /stats stay 0.
- Contract 1.6.0: a repeat sent while its booking is still being made answers 409 BookingInProgress
  (P11 waited and answered 201); 402, 409 and 503 leave a Cancelled reservation; 409 RoomWithdrawn and
  503 DepositUnconfirmed can leave a charge and its refund; notificationFailed is always false.

## Rejected

- **Two-phase commit with the card company.** It does not support prepare, and would not let us hold
  its locks if it did.
- **A choreographed saga** (each module reacting to the previous one's event). Nobody would own the
  question "is this booking finished?", and there would be no single in-tray.
- **Keeping the confirmation in a queue in memory.** The email is owed only as long as the process lives,
  as Step 1 showed.
- **Last write wins on the special request.** The tablet's fast clock would have silently dropped
  Maya's "late checkout".
