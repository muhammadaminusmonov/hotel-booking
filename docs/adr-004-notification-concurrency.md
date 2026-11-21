# ADR-004: Send confirmation emails from a bounded queue

- Status: accepted
- Date: 2026-11-21
- Supersedes: nothing. Extends ADR-003 (the booking rule in the database).

## Context

Sending the confirmation email inside the booking request made every booking wait for the mail
server: with a one-second sender, 30 bookings took 30.5 s and each guest waited 1.03 s
(`docs/queue-trace.md`). The room is the guest's the moment the reservation commits; the email
cannot change that answer, so the request should not wait for it. A mail server that is down would
even make a successful booking look like a failed one.

The obvious first fix, an unbounded queue, answers at once but has no limit: a burst of 30 left
29 emails in memory, and a burst of 30,000 would leave 30,000 until the process ran out of memory
and took the bookings down with the emails.

## Decision

Send confirmations from a **bounded in-memory queue** drained by a background worker
(`QueuedNotificationSender` in the Notifications module, behind the same `NotificationSender`
contract, so `BookingService` did not change).

- The queue holds 10 jobs (`HOTEL_QUEUE_CAPACITY`) and there is 1 worker (`HOTEL_WORKERS`).
- When the queue is full a confirmation is **refused and counted**, never waited for. The booking
  still succeeds.
- `GET /stats` publishes four counters: accepted, rejected, completed and queued. Once nothing is in
  flight, `accepted = completed + queued`.
- Stopping the app drains the queue before the worker stops.

The work is one stage, nobody waits for it, it needs a limit, and it shares no state except the
queue: a bounded queue with a worker is the simplest shape that fits all four.

## Alternatives considered

**No queue: keep sending inside the request.** Rejected by the measurement: one second per
booking, and a mail outage becomes a booking outage.

**An unbounded queue.** Rejected: it has no answer when the worker is slower than the bookings for
long enough. The limit becomes the machine's memory, reached by accident.

**An actor per room.** One mailbox per room would serialise each room's work, but it would also
pull the booking rule out of the database, which ADR-003 just decided against, and it is far more
than one email needs.

**A reactive pipeline.** Backpressure built into the protocol is excellent with many stages. This
work has only one stage.

**Fork–join.** It splits one piece of work into parts and waits for all of them. The email is not
part of the booking, and nobody waits for it.

**Structured concurrency.** It guarantees a task never outlives the request that started it, which
is exactly wrong here: the email must outlive the request.

**Software transactional memory.** It composes changes to shared in-memory state. There is no
shared state to compose; the queue is the only shared thing and it is already thread-safe.

## Consequences

- A booking now answers in milliseconds (18 ms measured with a one-second sender) and no longer
  depends on the mail server being up.
- **Under a burst, some guests get a room and no email.** In our burst of 30, 19 confirmations were
  refused. It is counted (`notificationsRejected`) rather than hidden, but those guests are not
  emailed.
- **A killed process loses everything still queued, and nothing records it.** A polite stop drains
  the queue (31 of 31 sent); without the drain 7 of 11 were still queued at exit and were lost.
  `kill -9` is always that case.
- The counters are the monitoring: a rejected count above zero in normal running means the bound,
  the worker count or the sender is wrong.
- The drain has no time limit yet, so a shutdown while work keeps arriving could hang.

## When to revisit

- When a lost confirmation stops being acceptable: the transactional outbox (P17).
- When `notificationsRejected` is regularly above zero outside bursts.
- When a second kind of background job appears: then a real job runner becomes cheaper than
  hand-written workers.
