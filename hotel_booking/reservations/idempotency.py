"""P11: idempotency keys - what makes a repeated booking request safe.

A client makes one key when the guest taps Book and sends it unchanged on every attempt at that
booking. The server claims the key in the same transaction as the booking, so a repeat collides on
the key instead of booking again, and is answered with the reservation the first attempt made.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class KeyClaim:
    """What the server found when it tried to claim a key.

      claimed = True     nobody had used this key: this is a new request, so do the work
      claimed = False    the key is already there, with the hash and the answer stored under it
    """
    claimed: bool
    stored_hash: str | None = None
    stored_reservation_id: str | None = None


class IdempotencyStore(Protocol):
    """The store of idempotency keys.

    It lives in the Reservations module, next to the reservations, for one reason: the key and the
    booking must be written in the SAME transaction, and two modules holding two database
    connections cannot promise that.
    """

    def claim(self, key: str, request_hash: str) -> KeyClaim:
        """Try to claim the key. The key is the primary key of its table, so a second claim collides
        in the database - and a SIMULTANEOUS second claim waits for the first transaction to end."""
        ...

    def complete(self, key: str, reservation_id: str) -> None:
        """The booking succeeded: record which reservation this key produced."""
        ...

    def release(self, key: str) -> None:
        """The booking was refused, so the key must not stay behind: a later attempt has to be free
        to try again."""
        ...

    def release_for(self, reservation_id: str) -> None:
        """P12c: the saga decided "not booked" for this reservation, so the key that produced it goes,
        in that same transaction. The saga knows the reservation, not the header the key came in."""
        ...
