# L04 notes

Peak: 3.33 searches a second (200 a minute, S1): 1,440 visitors × 20 searches = 28,800 a day ÷ 86,400 s = 0.33 a second, × peak factor 10.

Two copies of the app each keep their own list of reservations, so both could accept R7 for 12–14 Nov; with PostgreSQL there is one shared store that both copies ask, so they agree about R7.

A cached free-room search can be stale (it may still show R7 as free after Maya booked it), so the cache may only speed up the search: every booking must check PostgreSQL itself before it is Accepted.
