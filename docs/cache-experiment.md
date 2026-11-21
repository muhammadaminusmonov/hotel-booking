# Cache experiment: the free-room search

PostgreSQL is the source of truth. Redis keeps copies of search answers for 30 seconds.

## Measurements

1,000 searches for 12–14 Nov, one after another, with the measurement tool (`python tools/measure.py`).
Times from one laptop (MacBook, app and Docker on the same machine); yours will differ.

| Run | Searches | Database queries | Cache hits | Average | p95 |
|---|---|---|---|---|---|
| No cache | 1,000 | 2,000 | 0 | 2.1 ms | 3.8 ms |
| Cache-aside, TTL 30 s | 1,000 | 2 | 999 | 0.7 ms | 0.9 ms |

S1 asks for p95 ≤ 1 second: both runs meet it here, with two rooms and one user.
The cache removes 1,998 of 2,000 database queries. With 40 rooms it would remove
39,960 of 40,000.

The "No cache" row was measured with the P08 code and a cache that never keeps a copy,
so every search asked PostgreSQL as in P07. That is why its GET /stats difference also
shows cacheMisses 1,000: `{"searches":1000,"databaseQueries":2000,"cacheHits":0,"cacheMisses":1000}`.
The cache run: `{"searches":1000,"databaseQueries":2,"cacheHits":999,"cacheMisses":1}`.

## Stale result (Step 5, before invalidation)

Empty database and empty cache; the app was run with `invalidate()` switched off.

1. Search 12–14 Nov: R7 and R8 (a miss: the answer is cached for 30 s).
2. Maya books R7 for 12–14 Nov: 201 R101.
3. Search again within 30 s: R7 and R8. STALE: R7 is booked.
4. Omar asks for R7 for 13–15 Nov: 409 Unavailable. Booking reads PostgreSQL,
   not the cache, so the booking rule still holds.

## After invalidation (Step 6)

The same four requests with the finished app. Instead of emptying the database a second
time, R101 was cancelled first (DELETE → 204), so Maya's new booking is R102.

1. Search 12–14 Nov: R7 and R8 (a miss, stored under version 1).
2. Maya books R7 for 12–14 Nov: 201 R102. The app raises availability:version to 2.
3. Search again: R8 only. The key has a new version, so it missed and asked PostgreSQL. Fresh.
4. Omar asks for R7 for 13–15 Nov: 409 Unavailable.

Broken on purpose: with the invalidate line removed from POST, the test
"a booking and a cancel make the next search fresh" failed at its second search
(R7 was back in the answer). With the line put back, all 14 tests pass.

## Hot key and the next bottleneck (Step 7)

- New Year: everyone searches 31 Dec–2 Jan, so one key answers almost every search:
  availability:v{version}:2026-12-31:2027-01-02. Measured: 1,000 searches, 2 database
  queries, 999 hits, p95 1.4 ms.
- Booking R7 for New Year (201 R103) raised the version, and the next search was stored
  under a new key (availability:v2:2026-12-31:2027-01-02) next to the old v1 key, which
  Redis deletes when its 30 seconds are over. In a busy sale every booking throws that
  copy away, and the next search asks PostgreSQL again.
- Even with Redis on several servers, one key lives on one server, so that server does
  most of the work. Fixes for later: a short copy inside each app instance, or several
  copies of the key.
- Searches now cost Redis, not PostgreSQL. What is left for PostgreSQL is
  POST /reservations: 3 questions per booking, and they must be exact. Two bookings for
  R7 at the same moment can still both pass the check. That is the next bottleneck: P09.
