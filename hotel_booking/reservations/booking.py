from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from hotel_booking.notifications import Confirmation, NotificationSender
from hotel_booking.reservations.domain import DateRange, Guest, Reservation, ReservationStatus
from hotel_booking.reservations.versions import (MACHINE, Comparison, SpecialRequestEdit, SpecialRequestState,
                                                 advance, compare)
from hotel_booking.rooms import FrontDesk, Room

# P12b: what a booking takes from the guest's card, per night, in euros. The deposit is not given back
# when a guest cancels: that is the hotel's rule (docs/adr-008-sagas-and-one-database.md).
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

    def count_confirmed(self, room: Room, stay: DateRange) -> int:
        """Confirmed reservations only: a Pending one holds the room but is not booked yet."""
        ...

    # P12c Step 5: the special request, read under a row lock, and the two ways to write it.
    def lock_special_request(self, reservation_id: str) -> SpecialRequestState | None: ...
    def write_special_request(self, reservation_id: str, request_text: str | None,
                              version: dict[str, int]) -> None: ...
    def keep_clash(self, reservation_id: str, kept: SpecialRequestState, other_text: str | None,
                   other_version: dict[str, int]) -> None: ...


@dataclass(frozen=True)
class BookingResult:
    """Held with the new reservation's id, or why not: InvalidDates or Unavailable."""
    outcome: str
    reservation_id: str | None = None

    def __str__(self) -> str:
        return self.outcome if self.reservation_id is None else f"{self.outcome} {self.reservation_id}"


class BookingService:
    """Owns the booking rule. Uses only the public contracts of Rooms and Notifications.

    P12c: a booking is no longer one call. The saga in api_saga.py holds the room (hold), takes the
    deposit from the card company, then confirms (confirm) - or lets the room go (release). Each of the
    three runs in a transaction of its own.
    """

    def __init__(self, rooms: list[Room], store: ReservationStore, front_desk: FrontDesk,
                 notifications: NotificationSender, slow_step_seconds: float = 0) -> None:
        self.rooms = rooms
        self.store = store
        self.front_desk = front_desk
        self.notifications = notifications
        self.slow_step_seconds = slow_step_seconds

    def find_free_rooms(self, stay: DateRange) -> list[Room]:
        return [room for room in self.rooms if not self.store.has_overlap(room, stay)]

    def hold(self, guest: Guest, room: Room, stay: DateRange) -> BookingResult:
        """Saga step 1: write the reservation as Pending, which holds the room. Nothing is paid yet."""
        if not stay.is_valid():
            return BookingResult("InvalidDates")
        if not self.front_desk.in_service(room) or self.store.has_overlap(room, stay):
            return BookingResult("Unavailable")

        time.sleep(self.slow_step_seconds)  # 0 normally; the race tool makes this step slow

        reservation = Reservation(self.store.next_reservation_id(), guest, room, stay)  # born Pending
        try:
            self.store.save(reservation)
        except OverlapRejected:
            # Another request saved an overlapping reservation after our check and before our save.
            # The check was honest when it ran; it had simply stopped being true. The guest gets the
            # same answer either way.
            return BookingResult("Unavailable")
        return BookingResult("Held", reservation.id)

    def can_confirm(self, reservation_id: str) -> bool:
        """Saga step 3, asked first: is the held room still in service? The front desk has the last word."""
        reservation = self.store.find(reservation_id)
        return reservation is not None and self.front_desk.in_service(reservation.room)

    def confirm(self, reservation_id: str) -> None:
        """Saga step 3: the reservation is Confirmed, and its confirmation is written in the same
        transaction - the outbox row. A note that cannot be written fails the step."""
        reservation = self.store.find(reservation_id)
        if reservation is None or not reservation.confirm():
            raise LookupError(f"There is no held reservation {reservation_id} to confirm.")
        # Notifications gets its own message: the five fields it needs, not the Reservation.
        self.notifications.send_confirmation(
            Confirmation(reservation.id, reservation.guest.email, reservation.room.number,
                         reservation.stay.check_in, reservation.stay.check_out))

    def release(self, reservation_id: str) -> None:
        """The saga decided "not booked": the held room is let go. Already let go is fine."""
        reservation = self.store.find(reservation_id)
        if reservation is not None:
            reservation.release()

    def cancel(self, reservation_id: str) -> bool:
        reservation = self.store.find(reservation_id)
        return reservation is not None and reservation.cancel()

    def find_reservation(self, reservation_id: str) -> Reservation | None:
        """P12: one reservation, as whichever database this service was given has it."""
        return self.store.find(reservation_id)

    def edit_special_request(self, reservation_id: str, text: str | None,
                             based_on: dict[str, int]) -> SpecialRequestEdit:
        """P12c Step 5: compare the version the edit was based on with the stored one, counter by counter."""
        current = self.store.lock_special_request(reservation_id)
        if current is None or current.status != ReservationStatus.CONFIRMED:
            return SpecialRequestEdit("NotFound")
        if based_on.get(MACHINE, 0) > current.version.get(MACHINE, 0):
            return SpecialRequestEdit("Ahead")  # only this machine counts its own changes
        comparison = compare(based_on, current.version)
        if comparison in (Comparison.SAME, Comparison.NEWER):
            version = advance(based_on, current.version)
            self.store.write_special_request(reservation_id, text, version)
            return SpecialRequestEdit("Applied", text, version)
        if comparison == Comparison.OLDER:
            if current.text == text:
                # The same edit again, after its reply was lost: it is already stored.
                return SpecialRequestEdit("Applied", current.text, current.version)
            return SpecialRequestEdit("Stale")
        self.store.keep_clash(reservation_id, current, text, based_on)
        return SpecialRequestEdit("Clash")
