# P03 design notes

## Why design before code
Low-level design decides how the core program works at the level of each class: which classes exist, what data each one keeps, which methods each one has, and which class calls which. If the project is built in Go or Rust, which have no classes, the same decisions are made for structs and functions.

## Where the methods live
Cancel() lives in the Reservation class, because cancelling only changes the reservation's own status, and only the reservation knows its status.
HasOverlap() lives in the ReservationStore class, because only the store can see all the reservations of a room. It asks each reservation Blocks(), and each reservation uses DateRange.Overlaps() to compare the two pairs of dates.

## Activity traces
- Omar asks for R7 on 13–15 November, while Maya has 12–14. First diamond: is check-out after check-in? Yes. Second diamond: does a Confirmed booking share a night? Yes, the 13th. The request ends at "Unavailable · save nothing".
- Nora asks for R7 on 14–16 November, while Maya has 12–14. First diamond: is check-out after check-in? Yes. Second diamond: does a Confirmed booking share a night? No, Maya leaves on the 14th and Nora's first night is the 14th. The reservation is saved as Confirmed, the confirmation email is sent, and the request ends at "Accepted + reservation id" (R102).
- Omar asks for R8 on 15–15 November. First diamond: is check-out after check-in? No, both dates are the 15th, so there is no night at all. The request ends at "InvalidDates · save nothing"; the second diamond is never reached.

## Prediction
Nora books R7 14-16 Nov: Accepted R102. She shares no night with Maya (12–14), and Omar's request was refused, so the store holds only R101 and the next id is R102.
Result: the program printed "Nora books R7 14-16 Nov: Accepted R102", the same as the prediction.

## The race
Prediction: R7 will have 2 Confirmed reservations for 12–14 November, because both requests will check the store while it is still empty.

What happened: both Maya and Omar got "Accepted" (R101 and R102), and the store ended with 2 Confirmed reservations for R7 on the same nights, so rule R3 is broken. The problem appears between the two calls in Reserve: `store.has_overlap(room, stay)` (the check) and `store.save(reservation)` (the act), because the other request runs its check in the gap before the first one saves.

# P04 design notes

## Refactoring
In a refactoring, the way the code is organised changes (names, files, which class depends on which), but what the app does must not change at all.

Must stay the same:
- The tests from Step 2: all 6 still pass after every move.
- The demo output: the same nine lines as in P03.
- The race demo: still "Double booking!", because refactoring does not fix bugs.

## What our code breaks
- BookingService asks for exactly ReservationStore (D: dependency inversion).
  In P07 we would have to edit BookingService just to use a database.
- BookingService asks for exactly EmailSender (D and O: dependency inversion and open/closed).
  When the hotel wants SMS confirmations we would have to open BookingService and change its constructor and Reserve(), and in tests we cannot swap in a sender that fails, so we cannot prove that a failed email keeps the booking.

## Proof
- Tests: 6 passed after the refactoring (`python3 -m unittest -v` → Ran 6 tests, OK); 8 passed after Step 7.
- Demo: the same nine lines as in P03, line by line (`python3 main.py`).
- Race: still double-booked (`python3 main.py --race` → Maya: Accepted R101, Omar: Accepted R102, 2 Confirmed reservations, "Double booking!").

# P06 design notes

## Before
- Tests: 8 passed (`python3 -m unittest` → Ran 8 tests, OK).
- Demo: the nine expected lines, from "Free rooms 12-14 Nov: R7, R8" to "Confirmation emails sent: 2".
- Race: still double-booked (Maya: Accepted R101, Omar: Accepted R102, 2 Confirmed reservations, "Double booking!").

## Modules

| Module | Public contract (others may use) | Internal code (only the module, the wiring and the tests) |
|---|---|---|
| Rooms | Room, the room catalog promise (`RoomCatalog`) | `InMemoryRoomCatalog` |
| Reservations | BookingService, BookingResult, Reservation, DateRange, Guest, ReservationStatus, the store promise (`ReservationStore`) | `InMemoryReservationStore` |
| Payments | PaymentStatus, the payment service promise (`PaymentService`) | `SimulatedPaymentService` |
| Notifications | Confirmation, the notification sender promise (`NotificationSender`) | `EmailNotificationSender`, `SmsNotificationSender` |

## Architecture rules
1. Reservations uses only the public contracts of other modules: BookingService may use the Notifications contract, never the email sender. Notifications can change how it sends without touching booking.
2. Rooms does not depend on any other module: Rooms knows nothing about reservations, money or messages. It is the base everything else builds on.
3. Payments and Notifications do not depend on Reservations: the arrows point one way, from Reservations outwards, so there is never a dependency circle.

Checked by import-linter (`pyproject.toml`), run with `.venv/bin/lint-imports`.

## Broken on purpose
Rule 1 failed ("Reservations uses only the public contracts of other modules"). The message named `hotel_booking.reservations.booking -> hotel_booking.notifications.internal (l.8)`, which is BookingService's file importing EmailNotificationSender. The 8 normal tests still passed, so only the border check caught it. After removing the line: 3 kept, 0 broken.

## After
- Tests: 8 passed, plus 3 border contracts kept (11 green) — same 8 tests as Before.
- Demo: the same nine lines as Before (compared line by line).
- Race: still double-booked, as Before ("Double booking!"); P09 fixes it.

# P07 design notes

## Before
- Checks: 8 tests passed, then "Contracts: 3 kept, 0 broken" (11 green).
- docs/l04-notes.md holds the three L04 answers; its first line, the peak (3.33 searches a second), is where docs/capacity.md starts.

## API decisions
- Order of the free rooms: they come sorted as text by room number, so R10 comes before R7. The `after` cursor is compared as text too, so paging never skips or repeats a room.
- What a client compares: only `title` (Unavailable, InvalidDates, UnknownRoom, InvalidRequest, NotFound). `detail` is a sentence for people and we may reword it without breaking any client.
- Room type: not a fixed list in the API. It is data from the rooms table (Standard, Deluxe today), so a new type such as Suite needs no change to the contract.

## API tests
- GET /rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14 → 200 and the exact body with R7 Standard and R8 Deluxe, next null.
- POST Maya R7 12–14 Nov → 201 {"id":"R101","status":"Confirmed","notificationFailed":false}; then POST Omar R7 13–15 Nov → 409 Unavailable.
- POST with checkIn = checkOut = 2026-11-15 → 400 InvalidDates as application/problem+json.
- POST Maya, then DELETE /reservations/R101 twice → 204, then 404 NotFound.
- Broken on purpose: 409 changed to 201 in the second test → "AssertionError: 201 != 409", 1 failure; changed back.

## Where the new code lives
- hotel_booking/api.py is outside the four modules and imports only their public contracts, so the 3 border checks still pass.
- PostgresRoomCatalog (rooms/internal.py) and PostgresReservationStore (reservations/internal.py) are internal code; only main.py names them.
- BookingService is unchanged: it still talks to the ReservationStore promise, so swapping the list for PostgreSQL needed no edit to the booking rule (the dependency inversion from P04 paying off).
- One request = one unit of work: main.py opens a session, builds a store and a BookingService for it, and calls save_changes (UPDATE + commit) when the endpoint is done.
- Port 5432 is taken on this laptop by a PostgreSQL installed outside Docker, so docker-compose.yml publishes `${HOTEL_DB_PORT:-5432}` and we run with HOTEL_DB_PORT=5433. The default is still 5432.

## After
- Checks: 12 tests passed (8 behaviour + 4 API), then "Contracts: 3 kept, 0 broken" → 15 green. Demo: the same nine lines as P06. Race: still "Double booking!" (P09 fixes it).
- Seven answers: all seven requests in docs/api-check.md answered exactly as expected (200, 201, 409, 400, 200, 204, 404).
- Restart check: Maya booked R7 again (201 R102), the app was stopped and started, and the search showed only R8 free; psql shows R101 Cancelled and R102 Confirmed.

# P08 design notes

## Cache rule
- Booking never reads the cache: POST and DELETE ask PostgreSQL through BookingService; only GET /rooms/availability uses Redis.

## Where the new code lives
- hotel_booking/api.py: Stats (the four counters of GET /stats, behind a lock) and CountingReservationStore (adds 1 for every store call, then passes it on: the decorator idea from P04).
- hotel_booking/api_cache.py: AvailabilityCache, the key availability:v{version}:{checkIn}:{checkOut}, TTL 30 s. It talks to Redis through KeyValueStore (GET, SET with TTL, INCR), so the API tests use a dictionary instead of Redis.
- main.py connects to Redis (HOTEL_REDIS_PORT, default 6379) and stops at start-up if Redis does not answer.
- The version is raised only after the unit of work, when the booking or cancel is already saved.

## After
- Checks: 14 tests passed (8 behaviour + 6 API), then "Contracts: 3 kept, 0 broken" → 17 green. Demo: the same nine lines. Race: still "Double booking!" (P09 fixes it).
- Measurements, 1,000 searches for 12–14 Nov: no cache 2,000 queries, p95 3.8 ms; cache-aside 2 queries, 999 hits, p95 0.9 ms.
- Stale result: with invalidation off, the search kept showing R7 after Maya booked it (Omar still got 409). With invalidation on, the next search showed R8 only.

# P09 design notes

## Before
- Checks: 14 tests, then "Contracts: 3 kept, 0 broken" (17 green). docs/l05-notes.md is not written: L05 is not published on the course site yet.

## What changed
- Ids come from the PostgreSQL sequence reservation_ids (next_reservation_id in the store contract); counting the rows was a second race hiding the first.
- The store contract now promises that save refuses an overlap (OverlapRejected). The list store keeps it with a lock; PostgreSQL keeps it with the exclusion constraint reservations_no_overlap, which the store recognises by name (any other IntegrityError is re-raised).
- The INSERT runs inside a SAVEPOINT, so a refused INSERT does not spoil the rest of the request's transaction.
- HOTEL_SLOW_STEP (seconds between check and save) and HOTEL_PORT (second instance) in main.py.

## After
- Checks: 16 tests (8 behaviour + 8 API), then "Contracts: 3 kept, 0 broken" → 19 green. --race now prints "Only one guest has R7."
- Race tool: before the constraint, 2 × 201 with one instance (R104, R105) and with two (R106, R107); after it, one 201 and one 409 with one instance and with two, and exactly one confirmed row.
- Guard-row lock: the loser waited 0.91 s. Version check: nobody waited, the loser ran its check twice.
- A direct INSERT in psql is refused by reservations_no_overlap. The constraint only switched on after R107 was cancelled.

# P10 design notes

## Before
- Checks: 16 tests, then "Contracts: 3 kept, 0 broken" (19 green).

## Choosing the concurrency model (details in ADR-004)
- Actor: rejected, the work needs no per-room mailbox, and serialising bookings per room would move the booking rule out of the database (ADR-003).
- Reactive pipeline: rejected, there is only one stage.
- Fork–join: rejected, nobody waits for the email, and it is not part of the booking.
- Structured concurrency: rejected, the email must outlive the request that caused it.
- Software transactional memory: rejected, there is no shared state to compose.
- Kept: a bounded queue with one worker, because the work is one stage, nobody waits for it, and it needs a limit.
- What it still cannot do: survive the process dying. Queued emails are lost on kill -9 (transactional outbox, P17).

## Where the new code lives
- notifications/internal.py: EmailNotificationSender(send_seconds), QueuedNotificationSender (bounded queue.Queue, worker threads, counters, close with drain).
- notifications/__init__.py: NotificationCounts, so api.py reads the counters through the contract, never the internal code.
- main.py: HOTEL_EMAIL_SECONDS, HOTEL_QUEUE_CAPACITY (10), HOTEL_WORKERS (1); drains the queue when uvicorn stops.

## After
- Checks: 19 tests (8 behaviour + 8 API + 3 queue), then "Contracts: 3 kept, 0 broken" → 22 green.
- Email inside the request: 30 bookings 30.5 s, slowest 1.03 s. With the queue: one booking 18 ms; 30 bookings 0.1 s.
- Bound 10: accepted 11, rejected 19, queued 10; eleven seconds later completed 11, queued 0.
- Polite stop drained 22 waiting emails (31 accepted = 31 completed); without the drain 7 of 11 were left queued at exit.

# P11 design notes

## Before
- Checks: 19 tests, then "Contracts: 3 kept, 0 broken" (22 green).
- Step 1 test (the same key twice makes one booking and returns the same id) asserts two 201s with identical bodies and one stored reservation. Against the P10 app the retry gets 409 Unavailable: P09's rule refuses Maya's retry because R7 is taken - by Maya.

## What changed
- db/init.sql: table idempotency_keys (key PRIMARY KEY, request_hash, reservation_id, created_at).
- The unit of work is now one explicit transaction shared by the reservations and the keys; a 2xx answer commits, anything else rolls back. It takes the request's work as a function, because it must see the answer before it commits.
- A duplicate key (SQLSTATE 23505, caught exactly, inside a savepoint) now means "this request was seen before": do not book, read the stored row and answer with the reservation it names.
- request_hash = md5 of guestName|guestEmail|room|checkIn|checkOut. Same hash: 201 with the stored booking. Different hash: 422 IdempotencyKeyReused.
- No Idempotency-Key header: exactly the P10 path.
- A refused booking releases its key, so a later attempt can try again.
- Two INSERTs of the same room and nights at once can deadlock inside the exclusion constraint (40P01); the store runs the INSERT once more from its savepoint.
- hotel_booking/api_retry.py: with_backoff - 100 ms doubling to 3200 ms, full jitter, stops at a deadline measured on a clock that counts the attempts too.
- docs/openapi.yaml 1.3.0: optional Idempotency-Key header and the 422.

## After
- Checks: 23 tests, then "Contracts: 3 kept, 0 broken" (26 green).
- On PostgreSQL: k-7f3a twice -> R101 both times, one row. k-7f3a for R8 -> 422. Three simultaneous requests with one new key -> three 201s, all R103, one row. A refused booking with a key -> 409 and no key row left. No header -> P10 behaviour (409 for R7, 201 for R8).
- --demo and --race unchanged ("Only one guest has R7.").

# P12 design notes

## Before
- Checks: 23 tests, then "Contracts: 3 kept, 0 broken" (26 green).

## What changed
- docker-compose.yml: a `replica` service (postgres:18, `pg_basebackup -R -X stream -S replica` on first start, then follows db), published on `${HOTEL_REPLICA_PORT:-5433}`. On this laptop 5432 is taken, so run with HOTEL_DB_PORT=5433 HOTEL_REPLICA_PORT=5434.
- db/pg_hba.conf (new): lets the replica ask for the replication stream. db/init.sql: the replication slot `replica`.
- GET /reservations/{id}: the guest's booking page (find_reservation on the booking service, no new SQL).
- main.py: a second engine to the replica, and `reads(wanted, work)` - one read, no transaction, falls back to the primary on OperationalError.
- hotel_booking/api_reads.py: ReadYourWrites. A 201 or 204 sets the cookie `hotel-wrote-at`; for 5 s (HOTEL_READ_YOUR_WRITES_SECONDS) that client's reads go to the primary, everyone else's to the replica. Every read answers `Hotel-Read-From`.
- docs/openapi.yaml 1.4.0 (and IdempotencyKeyReused added to the Problem titles, missed in P11).

## Why the refresh said 404
- With the replica's replay paused, Maya's booking was committed on the primary, but her refresh went to the replica, which had not replayed it yet - so the replica truthfully had no R101.

## After
- Checks: 27 tests, then "Contracts: 3 kept, 0 broken" (30 green).
- Live, replay paused: booking R102 with the cookie -> 200 from primary; without the cookie -> 404 from replica; with the cookie 6 s later -> 404 from replica. Measurements and the two stop experiments in docs/replica-lag.md.
- Local setup note: Docker is not installed on this laptop right now, so P12 ran on two local PostgreSQL 16 servers (primary 5433, replica 5435) and a small Redis stand-in. The compose file is written as the practice gives it but was not started here.

# P12b design notes

## Before
- Checks: 27 tests, then "Contracts: 3 kept, 0 broken" (30 green).

## What changed
- A booking takes a deposit, 120 EUR a night (DateRange.nights), through the Payments contract (take_deposit now gets the guest's email; new status Unavailable). Taken after the id and before the save, so a guest who cannot pay leaves nothing behind.
- payments/internal.py: InMemoryPaymentService (tests, demo, race) and PostgresPaymentService (conditional UPDATE of the account, then the payment row, in the request's payments transaction). SimulatedPaymentService is gone.
- hotel_booking/api_commit.py: TwoPhaseCommit, PostgresParticipant, PostgresDecisionLog. The coordinator has its own small connection pools, because COMMIT PREPARED cannot run inside a transaction and must never wait for a connection a request holds.
- main.py: the payments engine (2 s connect timeout), and the unit of work: non-2xx rolls back both; 2xx without a deposit commits the hotel database alone; 2xx with a deposit goes through the coordinator. HOTEL_CRASH_BETWEEN_PHASES=1 kills the app after the decision.
- New answers: 402 DepositDeclined, 503 NotBooked. docs/openapi.yaml 1.5.0.
- db/payments.sql (accounts, payments), the decisions table in db/init.sql, the payments service in docker-compose.yml, max_prepared_transactions=10 on db, replica and payments. tools/commit_cost.py.

## After
- Checks: 31 tests, then "Contracts: 3 kept, 0 broken" (34 green).
- Live: nora-r8 201 (R101), ali-r7 402, payments stopped -> maya-r8 503 in 4 ms, started -> 201 (R104). Three decisions, three payments, nothing prepared on either side.
- By hand, the coordinator killed between phases, and the cost: docs/two-databases.md and docs/two-phase-cost.md.
- Local setup: payments database on port 5436 (HOTEL_PAYMENTS_PORT=5436), since 5434 is used by the replica on this laptop.

# P12c design notes

## Before
- Checks: 31 tests, then "Contracts: 3 kept, 0 broken" (34 green).

## What changed
- The booking is a saga (hotel_booking/api_saga.py): hold the room as Pending, charge the card company under `c-R<n>`, confirm. Progress in `saga_runs`; a refused later step cancels the reservation and frees the Idempotency-Key in the same transaction, then refunds `r-R<n>`. Unfinished runs are driven on at start-up; `stuck` runs wait in the in-tray.
- Payments became a card company stand-in (accounts, charges in db/payments.sql); two-phase commit is gone (api_commit.py, test_commit.py, tools/commit_cost.py and the decisions table removed).
- The confirmation goes through an outbox: a row in the confirm transaction, a relay that publishes first and marks second (notifications/outbox.py), a broker stream (notifications/broker.py) and an email service that skips note ids it already handled (notifications/email_service.py, emails table).
- Special requests carry version vectors (reservations/versions.py): PUT /reservations/{id}/special-request answers 200, 409 VersionStale or 409 EditClash; clashes are kept in the clashes table.
- Rooms can be taken out of service (rooms.in_service). New answers: 409 RoomWithdrawn, 503 DepositUnconfirmed, 409 BookingInProgress. docs/openapi.yaml 1.6.0.
- docker-compose.yml: a `broker` service (a second Redis, written to disk on every note).

## After
- Checks: 45 tests, then "Contracts: 3 kept, 0 broken" (48 green).
- Live traces: docs/outbox-trace.md, docs/saga-trace.md, docs/clash-report.md. Decision: docs/adr-008-sagas-and-one-database.md (ADR-007 superseded).
- End state: no unsent outbox rows; the in-tray holds only R103 (Nora, refund refused - left on purpose, she is owed 240 EUR); every balance equals starting balance minus charges plus refunds.
- Local setup: still no Docker, so the broker ran as the Redis stand-in on port 6381 (saving to disk after every write); the compose broker service was written but not started.

## If the hotel kept its own money
- The deposit would move back inside one database: booking and deposit in one transaction, and the saga, its in-tray and its refunds would go away.
