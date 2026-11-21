# The interleaving that double-books R7

## What I ran

`python tools/race_http.py` sends two `POST /reservations` for room R7, 2026-11-12 to
2026-11-14, at the same moment: one for Maya, one for Omar (500 ms later). The app was
started with `HOTEL_SLOW_STEP=1`, so every booking waits one second between checking and saving.
(The ids are R104 and R105, not R101 and R102, because this database already had three
reservations from P08 and the sequence started above them.)

```
Two bookings for R7, 2026-11-12 to 2026-11-14, sent at the same moment.

Maya -> 201 Created   {"id":"R104","status":"Confirmed","notificationFailed":false}
Omar -> 201 Created   {"id":"R105","status":"Confirmed","notificationFailed":false}

Confirmed reservations for R7 on 12-14 Nov: 2
DOUBLE BOOKED: the room has two confirmed reservations for the same nights.
```

psql afterwards: R104 and R105, both R7, both 2026-11-12 to 2026-11-14, both Confirmed.

## The interleaving, statement by statement

| # | Maya's request | Omar's request | What the database holds |
|---|---|---|---|
| 1 | `BEGIN` (her unit of work) | | no confirmed reservation for R7 on these nights |
| 2 | overlap check `SELECT EXISTS(...)` -> false | | unchanged |
| 3 | | `BEGIN` (0.5 s later) | unchanged |
| 4 | | overlap check -> false | unchanged: Maya has inserted nothing yet (she is in her 1 s slow step) |
| 5 | `nextval` -> 104, `INSERT R104` | | R104 exists, uncommitted and invisible to Omar |
| 6 | `COMMIT` | | R104 is visible to everyone |
| 7 | | `nextval` -> 105, `INSERT R105` | nothing refuses it: no rule in the table says R104 and R105 may not both exist |
| 8 | | `COMMIT` | R104 and R105 are both Confirmed for the same nights |

Both requests read "no clash", and both were telling the truth when they read it. The gap
between the check (2, 4) and the INSERT (5, 7) is the whole bug: the check and the save are
two separate statements, and another transaction fits between them.

## Which anomaly this is

Write skew: each transaction reads the same set (confirmed R7 reservations overlapping the
stay), finds it empty, and then inserts a different row. Repeatable Read does not stop it,
because no row that either transaction read was changed: the clash is a new row, not a changed one.
Serializable would stop it, by aborting one of the two with a serialization failure.

## The invariant this breaks

> A room never has two Confirmed reservations covering the same night.

## Why locking the reservation rows cannot fix it

`SELECT ... FOR UPDATE` locks the rows a query returns, and at check time the overlap query
returns none. You cannot lock a row that does not exist yet. That is why Step 5 locks a guard row instead.

## The four repairs, and what each one cost

| Repair | Did it stop the double booking? | What it cost, measured |
|---|---|---|
| In-process lock | With one instance, yes (`python main.py --race`: "Only one guest has R7."). With two, no: Maya on 5080 and Omar on 5081 both got 201 (R106 and R107). | Nothing, and it is worth nothing once there are two processes. The real app does not even use it: the lock is in the list store, and the app uses the PostgreSQL store. |
| `SELECT ... FOR UPDATE` on a guard row | Yes | Omar waited **0.91 seconds** at his `FOR UPDATE` for a room he was never going to get (two real sessions, R8, 20–22 Nov, Maya's transaction open for 1 s). Every booking for a room queues behind the one in front. |
| Optimistic version checking | Yes | **Nobody waited.** Both read version 0 without a lock; Omar's `UPDATE ... WHERE version = 0` matched 1 row, Maya's matched 0 rows, so she started again, read version 1, saw the clash and refused. She ran her check twice. |
| Exclusion constraint | Yes, with one instance and with two: one 201 (R110, R112), one 409, one confirmed row. A direct `INSERT` in psql was refused too. | Only covers a rule inside one table; the violation (SQLSTATE 23P01) must be mapped to a readable 409; and it would not switch on until the double booking (R106/R107) was cleaned up. |

A rule that several processes must obey has to live in the one thing they all share: the database.

The two middle repairs are the pessimistic and the optimistic answer to the same question:
one makes the loser **wait**, the other makes the loser **redo**.

## What it took to turn the constraint on

The table still held the double booking from Step 4, and PostgreSQL refused:

```
ERROR:  could not create exclusion constraint "reservations_no_overlap"
DETAIL:  Key (room, daterange(check_in, check_out, '[)'::text))=(R7, [2026-11-12,2026-11-14)) conflicts with key (room, daterange(check_in, check_out, '[)'::text))=(R7, [2026-11-12,2026-11-14)).
```

I cancelled R107 (`UPDATE reservations SET status = 'Cancelled' WHERE id = 'R107'`), and then
the same `ALTER TABLE` worked. In a real hotel somebody would have had to phone Omar.

## What I kept

The exclusion constraint, with the pre-check left in front of it. It is the only one of the four
that no code path can forget: a new endpoint, a background job, a script or someone typing
`INSERT` into psql all hit it. The pre-check stays so the ordinary case still answers a clean
`409 Unavailable`.
