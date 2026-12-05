# Two databases, one booking

Done on 2026-12-05 with three local PostgreSQL 16 servers: the hotel database (5433), its replica
(5435) and the payments database (5436). Docker is not installed on this laptop at the moment, so the
servers run directly; the SQL is exactly what the practice types into `docker compose exec ... psql`.

## One after the other (Step 2)

Omar books R8 for the night of 24 December: booking R901 and a deposit of 120 EUR.

| Moment | Hotel database | Payments database |
|--------|----------------|-------------------|
| Both pieces of work done | R901 written, not committed | 120 taken from Omar, payment written, not committed |
| The hotel database commits | R901 committed: everybody can see it | still not committed |
| The app dies before the second COMMIT (psql quit) | R901 Confirmed | rolled back: no payment for R901, Omar still has 500.00 |

A booking with no payment. Nothing anywhere records that the two belonged together, so nothing will
ever finish the second half. The only repair is by hand - `DELETE FROM reservations WHERE id = 'R901'` -
and only if somebody notices.

## Promises first (Step 2)

The same booking, R902, with `PREPARE TRANSACTION` instead of `COMMIT`.

| Moment | Hotel database | Payments database |
|--------|----------------|-------------------|
| Both prepared | booking-R902: nobody can see it (r902_visible = 0) | payment-R902: Omar still shows 500.00 |
| Both psql sessions closed | still prepared | still prepared |
| Decision written | decisions: R902 commit | - |
| COMMIT PREPARED on both | R902 Confirmed | 120.00 taken, Omar has 380.00 |

The promises outlived the sessions that made them. Whoever comes back - me, or a restarted
coordinator - can finish the job, because each side is still holding its half. Afterwards
`pg_prepared_xacts` was empty on both.

## The coordinator killed between the phases (Step 5)

The app ran with `HOTEL_CRASH_BETWEEN_PHASES=1`. Maya booked R7 for 12-14 November; curl got no
answer (exit 52, empty reply) and the app's last line was:
"booking-R105 and payment-R105 are prepared and the decision is written; stopping before either
database is told."

What it left:

- hotel database: `booking-R105` prepared; payments database: `payment-R105` prepared.
- Maya's balance already showed 260.00 to nobody but the promise; R105 was invisible.

Who waited, and on what: with the app restarted normally, Omar booked R7 for 13-15 November (the 13th
is one of Maya's nights). His request got no answer. `pg_stat_activity` showed his session waiting on
a `transactionid` lock, blocked by `{0}` - no session at all. `pg_locks` with no pid: six on the hotel
database (reservations x2, reservations_pkey, reservations_no_overlap, reservation_ids, and the
transaction id) and four on payments (accounts, accounts_pkey, payments, and the transaction id).
The promise holds them, and no timeout ends them.

How I finished it: the decisions table said `R105 | commit`, so `COMMIT PREPARED 'booking-R105'` on
the hotel database and `COMMIT PREPARED 'payment-R105'` on payments - never the other way round,
because a database may already have been told. Omar's request then answered 409 Unavailable, 10.6 s
after he sent it. R7 is Maya's (R105), she has 20.00, Omar still 380.00, and `pg_prepared_xacts` is
empty on both.

| The decisions table says | On both databases |
|---|---|
| commit | COMMIT PREPARED |
| nothing for that reservation | ROLLBACK PREPARED (commit is always written first, so nobody was told to commit) |
| abort | ROLLBACK PREPARED |
