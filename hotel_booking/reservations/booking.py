from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from hotel_booking.notifications import Confirmation, NotificationSender
from hotel_booking.payments import PaymentService, PaymentStatus
from hotel_booking.reservations.domain import DateRange, Guest, Reservation
from hotel_booking.rooms import Room

# P12b: what a booking takes from the guest's account, per night, in euros. The deposit is not given
# back when a guest cancels: that is the hotel's rule (docs/adr-007-two-phase-commit.md).
DEPOSIT_PER_NIGHT = Decimal(120)


class OverlapRejected(Exception):
    """The store refused a save because it would give the room two Confirmed reservations
    covering the same night.

    Every store promises this, and the promise is part of the ReservationStore contract. How a
    store keeps it is its own business: the list store checks inside save, and PostgreSQL refuses
    the INSERT with the exclusion constraint reservations_no_overlap. BookingService turns it into
    Unavailable - the same answer the pre-check gives - so a guest never sees a database error.
    """


class ReservationStore(Protocol):
    """What BookingService needs from storage. Today a list in memory; from P07 a database."""

    def count(self) -> int: ...
    def has_overlap(self, room: Room, stay: DateRange) -> bool: ...

    def next_reservation_id(self) -> str:
        """The id for the next reservation.

        The store owns this, because only the store can hand out an id that no other request can
        also be given. Counting the rows and adding one cannot: two requests that count before
        either has saved both get R101, and the second INSERT then fails on the primary key instead
        of on the booking rule. PostgreSQL answers from a sequence; the list store counts, which is
        safe there because it holds a lock.
        """
        ...

    def save(self, reservation: Reservation) -> None:
        """Writes the reservation.

        Raises OverlapRejected if writing it would give the room two Confirmed reservations
        covering the same night. The pre-check in reserve() usually catches that first; this
        promise is what makes the rule true when two requests check at the same moment.
        """
        ...

    def find(self, reservation_id: str) -> Reservation | None: ...
    def count_confirmed(self, room: Room, stay: DateRange) -> int: ...


@dataclass(frozen=True)
class BookingResult:
    outcome: str
    reservation_id: str | None = None
    notification_failed: bool = False

    def __str__(self) -> str:
        return self.outcome if self.reservation_id is None else f"{self.outcome} {self.reservation_id}"


class BookingService:
    """Owns the booking rule. Uses only the public contracts of Rooms, Payments and Notifications."""

    def __init__(self, rooms: list[Room], store: ReservationStore, payments: PaymentService,
                 notifications: NotificationSender, slow_step_seconds: float = 0) -> None:
        self.rooms = rooms
        self.store = store
        self.payments = payments
        self.notifications = notifications
        self.slow_step_seconds = slow_step_seconds

    def find_free_rooms(self, stay: DateRange) -> list[Room]:
        return [room for room in self.rooms if not self.store.has_overlap(room, stay)]

    def reserve(self, guest: Guest, room: Room, stay: DateRange) -> BookingResult:
        if not stay.is_valid():
            return BookingResult("InvalidDates")
        if self.store.has_overlap(room, stay):
            return BookingResult("Unavailable")

        time.sleep(self.slow_step_seconds)  # 0 normally; the race tool makes this step slow

        reservation = Reservation(self.store.next_reservation_id(), guest, room, stay)
        # P12b: the deposit comes before the save, so a guest who cannot pay leaves nothing behind -
        # in a list in memory as well as in PostgreSQL. In PostgreSQL the two writes are in two
        # databases, and the unit of work in main.py commits them both or neither.
        paid = self.payments.take_deposit(reservation.id, guest.email, DEPOSIT_PER_NIGHT * stay.nights())
        if paid == PaymentStatus.DECLINED:
            return BookingResult("DepositDeclined")
        if paid == PaymentStatus.UNAVAILABLE:
            return BookingResult("PaymentsUnavailable")
        try:
            self.store.save(reservation)
        except OverlapRejected:
            # Another request saved an overlapping reservation after our check and before our save.
            # The check was honest when it ran; it had simply stopped being true. The guest gets the
            # same answer either way.
            return BookingResult("Unavailable")
        try:
            # Notifications gets its own message: the five fields it needs, not the Reservation.
            self.notifications.send_confirmation(
                Confirmation(reservation.id, guest.email, room.number, stay.check_in, stay.check_out))
        except Exception:
            # R6: the booking is already saved, so a failed message must not undo or hide it.
            return BookingResult("Accepted", reservation.id, notification_failed=True)
        return BookingResult("Accepted", reservation.id)

    def cancel(self, reservation_id: str) -> bool:
        reservation = self.store.find(reservation_id)
        return reservation is not None and reservation.cancel()

    def find_reservation(self, reservation_id: str) -> Reservation | None:
        """P12: one reservation, as whichever database this service was given has it."""
        return self.store.find(reservation_id)
