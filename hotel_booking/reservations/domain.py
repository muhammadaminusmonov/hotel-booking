from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from hotel_booking.rooms import Room


# The stay: check-in day included, check-out day excluded (half-open).
@dataclass(frozen=True)
class DateRange:
    check_in: date
    check_out: date

    def is_valid(self) -> bool:
        return self.check_out > self.check_in

    # P12b: the deposit is charged per night. 12-14 Nov is two nights: the 12th and the 13th.
    def nights(self) -> int:
        return (self.check_out - self.check_in).days

    # Two stays overlap when they share at least one night.
    def overlaps(self, other: DateRange) -> bool:
        return self.check_in < other.check_out and other.check_in < self.check_out


@dataclass(frozen=True)
class Guest:
    name: str
    email: str


class ReservationStatus(Enum):
    # P12c: held while the saga is still taking the deposit and asking the front desk. Not booked yet,
    # but the room is held: nobody else can book those nights until it is Confirmed or Cancelled.
    PENDING = "Pending"
    CONFIRMED = "Confirmed"
    CANCELLED = "Cancelled"


# The statuses that hold a room. Pending is the semantic lock: the database does not know what it
# means, so every query that asks "is this room free?" has to count it.
HOLDS_THE_ROOM = (ReservationStatus.PENDING, ReservationStatus.CONFIRMED)


class Reservation:
    def __init__(self, reservation_id: str, guest: Guest, room: Room, stay: DateRange,
                 status: ReservationStatus = ReservationStatus.PENDING) -> None:
        self.id = reservation_id
        self.guest = guest
        self.room = room
        self.stay = stay
        self.status = status
        # P12c Step 5: what the guest asked for (None: nothing), and one counter per machine that changed it.
        self.special_request: str | None = None
        self.version: dict[str, int] = {}

    # A reservation blocks a request when it holds the same room and shares a night.
    def blocks(self, room: Room, stay: DateRange) -> bool:
        return self.status in HOLDS_THE_ROOM and self.room == room and self.stay.overlaps(stay)

    def confirm(self) -> bool:
        """P12c: the saga's last step. Only a held reservation can be confirmed."""
        if self.status != ReservationStatus.PENDING:
            return False
        self.status = ReservationStatus.CONFIRMED
        return True

    def release(self) -> bool:
        """P12c: the saga decided "not booked", so the held room is let go."""
        if self.status != ReservationStatus.PENDING:
            return False
        self.status = ReservationStatus.CANCELLED
        return True

    def cancel(self) -> bool:
        """The guest's own cancel: only a Confirmed reservation."""
        if self.status != ReservationStatus.CONFIRMED:
            return False
        self.status = ReservationStatus.CANCELLED
        return True
