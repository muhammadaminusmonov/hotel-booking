# The confirmation email, taken out of the request

All runs: the app with `HOTEL_EMAIL_SECONDS=1` (the email sender takes one second, like a slow
mail server), then `python tools/burst.py` (30 bookings, R7 and R8, one night each, 1–15 December,
all legal). Between runs the burst's bookings were cancelled through the app, so every run starts
with free rooms. Times from one laptop.

## What the email was costing the guest

The email sent inside the request (P09 behaviour):

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 1.03 s
Total: 30.5 s
```

Thirty seconds for about thirty milliseconds of booking work. Every guest waited a full second
for an email about a room that was already theirs.

## With a queue in front of the sender

One booking (R8, 20–21 Dec) with the queued sender: `201` in **18 ms**. The email was handed to the
queue (`notificationsAccepted: 1`) and the worker sent it afterwards; nobody waited for it.

## Why an unbounded queue is not the answer

`HOTEL_QUEUE_CAPACITY=10000`, so in practice nothing is ever refused:

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 19 ms
Total: 0.1 s

GET /stats
{"searches":0,"databaseQueries":93,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":31,"notificationsRejected":0,"notificationsCompleted":1,"notificationsQueued":29}
```

(31 accepted: the single booking above plus the 30 of the burst.) Every guest was answered at once,
and 29 emails were sitting in memory waiting for a worker that sends one a second.

With a burst of thirty thousand, thirty thousand emails would sit in memory with nothing refusing
them, until the process ran out of memory and took the bookings down with the emails.

## With a bound, and counted rejections

Default capacity 10, one worker:

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 26 ms
Total: 0.1 s

GET /stats
{"searches":0,"databaseQueries":120,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":11,"notificationsRejected":19,"notificationsCompleted":0,"notificationsQueued":10}
```

Eleven seconds later:

```
{"searches":0,"databaseQueries":120,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":11,"notificationsRejected":19,"notificationsCompleted":11,"notificationsQueued":0}
```

- accepted 11 + rejected 19 = 30, and queued never went above 10.
- After the worker caught up: accepted 11 = completed 11 + queued 0. Everything the queue took, it sent.
- All 30 guests have their rooms; 19 of them got no email, on purpose, and the number says so.

If `notificationsRejected` is above zero in normal running (not during a burst), the bound or the
number of workers is too small for the real load, or the mail server is too slow.

## What stopping the app does

Polite stop (SIGINT, like Ctrl+C) with the drain, after the unbounded burst:

```
Stopping the app with 31 confirmations accepted and 8 sent so far...
Draining the notification queue: 22 to go
Notification worker stopped. accepted=31  completed=31  queued=0
```

The process took 24 s to exit, because it sent the 22 waiting emails first. Nobody was owed an email.

The same stop without the drain (bounded queue, 3 s after a burst):

```
Stopping the app with 11 confirmations accepted and 3 sent so far...
(no drain)
Notification worker stopped. accepted=11  completed=4  queued=7
```

accepted 11 = completed 4 + queued 7 still holds at that moment. Nothing is lost yet: the 7 are
still on the queue. They are lost a moment later, when the process exits and the queue goes with
it, and no counter changes and no log line says that 7 guests were owed an email.

## What this design still loses

The queue lives in memory. A polite stop drains it, but `kill -9`, a crashed container or a power
cut loses every queued confirmation, while the reservations themselves are safe in PostgreSQL.
Nothing records what was lost. The counters make the loss visible while the app is running, but
not after it dies.

The honest fix is a transactional outbox: write the confirmation job into the database in the same
transaction as the booking, so the booking and its email are saved or lost together. P17 builds it.
Also, the drain has no time limit: if new work kept arriving, a shutdown could hang.
