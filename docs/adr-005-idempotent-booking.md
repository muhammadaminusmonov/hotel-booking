# ADR-005: A booking can be retried safely

- Status: accepted
- Date: 2026-12-05
- Supersedes: nothing. Works beside ADR-003 (the booking rule in the database).

## Context

A client that gets no reply to `POST /reservations` cannot tell what happened. There are three
cases it cannot tell apart: the request never arrived, the server crashed before COMMIT, or the
booking committed and the reply was lost. Only the third leaves a reservation behind, and nothing
the client can see says which case it is in.

Retrying blindly is right in the first two cases and wrong in the third: P09's exclusion constraint
refuses the retry with 409 Unavailable, because the room is already booked - by the same guest. The
P11 Step 1 test showed exactly this. Maya is told the room is taken while the hotel holds it for her.
Telling clients "never retry" is no better: then a lost reply loses the booking.

## Decision

A client may send an `Idempotency-Key` header with `POST /reservations`. The client makes the key
once, when the guest taps Book, and sends it unchanged on every attempt at that booking.

The server claims the key and makes the booking in ONE transaction:

1. insert the key, with a hash of the request, into `idempotency_keys` (the key is the primary key);
2. make the booking exactly as before;
3. write the reservation id next to the key;
4. commit only if the answer is a success; otherwise roll back, so a refused booking leaves no key.

If step 1 fails with a duplicate key (SQLSTATE 23505, caught exactly, inside a savepoint) the request
was seen before, and nothing is booked. The server compares the stored hash
(md5 of `guestName|guestEmail|room|checkIn|checkOut`):

- the hash matches -> 201 with the reservation the first attempt made;
- the hash differs -> 422 `IdempotencyKeyReused`.

Two requests with the same key at the same moment cannot both book: the second INSERT of the key
waits for the first transaction, then finds the key taken and answers like any retry. (Checked on
PostgreSQL: three simultaneous requests, three 201s naming R103, one row.)

The repeat answers with the stored reservation id and the status of a successful booking. It is not
a byte-for-byte replay of the first answer: if the booking was cancelled in between, the repeat still
says Confirmed, and a client learns the current state from the reservation itself.

A request without the header behaves exactly as in P10.

Clients retry with exponential backoff from 100 ms, doubling to a 3200 ms cap, with full jitter,
and stop at the caller's deadline (`hotel_booking/api_retry.py`). They retry only what may succeed
next time - a timeout, a lost connection, a 503 - never a 400 or a 422.

## Consequences

- A retry after a lost reply gets the booking the first attempt made, so a guest is never told her
  own room is taken, and the client never has to work out what happened.
- It costs a table, one row per booking attempt, and a cleanup job. Keys are kept 24 hours, chosen
  to be far longer than any client keeps retrying. **A key deleted too early turns a retry back into
  a new booking**, so this lifetime must not be shortened casually.
- Every request now runs in one explicit transaction that the answer commits or rolls back, so each
  handler hands its answer back to the unit of work instead of writing it out itself.
- The guarantee covers only what happens inside one database. If a later step calls a payment
  provider, no transaction spans both; the attempt will have to be recorded before the call and
  marked done after it.
- It does not replace the exclusion constraint from ADR-003. That stops two bookings of one room
  for the same nights; this makes a repeated request get the answer the first one got. Both are
  needed, and neither does the other's job.

## Rejected

- **Check whether a matching booking already exists before retrying.** The check travels over the
  same network that just failed, and "a booking like this one" is not well defined: a guest may
  really want two bookings that look alike.
- **Ask the client to find out before retrying.** It has nobody to ask - that is the situation that
  started this.
- **Write the key first and commit it, then book.** If the server dies between the two, the key
  exists without a booking, and every retry is told about a reservation that was never made.
- **Retry immediately, or a fixed number of times.** Clients that failed together come back
  together and repeat the overload; a fixed count ignores how long the caller is still waiting.
