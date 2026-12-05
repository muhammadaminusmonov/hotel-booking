from __future__ import annotations

import threading
from datetime import date

import json

from sqlalchemy import exists, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from hotel_booking.reservations.booking import OverlapRejected
from hotel_booking.reservations.domain import HOLDS_THE_ROOM, DateRange, Guest, Reservation, ReservationStatus
from hotel_booking.reservations.idempotency import KeyClaim
from hotel_booking.reservations.versions import SpecialRequestState
from hotel_booking.rooms import Room

# The name of the exclusion constraint in db/init.sql. The store recognises this one violation
# and turns it into OverlapRejected; any other IntegrityError is a real fault and is re-raised.
NO_OVERLAP_CONSTRAINT = "reservations_no_overlap"

# P11: PostgreSQL's SQLSTATE for "this row already exists". On idempotency_keys it is the signal
# that this request is a retry. Caught exactly, the way the overlap is: anything else is a real fault.
UNIQUE_VIOLATION = "23505"

# P11: PostgreSQL's SQLSTATE for "deadlock detected": it cancelled this statement to break a cycle.
DEADLOCK_DETECTED = "40P01"


class InMemoryReservationStore:
    """Keeps reservations in a list. PostgresReservationStore below has the same methods."""

    def __init__(self) -> None:
        self._rows: list[Reservation] = []
        # save must check and append without another thread fitting in between: this list is the
        # whole database here, so this lock is this store's version of the exclusion constraint.
        self._lock = threading.Lock()
        # P12c Step 5: the clashes kept, as (reservation, kept text, kept version, other text, other version).
        self.clashes: list[tuple[str, str | None, dict[str, int], str | None, dict[str, int]]] = []

    def count(self) -> int:
        return len(self._rows)

    def has_overlap(self, room: Room, stay: DateRange) -> bool:
        return any(row.blocks(room, stay) for row in self._rows)

    def next_reservation_id(self) -> str:
        with self._lock:
            return f"R{101 + len(self._rows)}"

    def save(self, reservation: Reservation) -> None:
        with self._lock:
            if self.has_overlap(reservation.room, reservation.stay):
                raise OverlapRejected(
                    f"{reservation.room.number} already has a confirmed reservation for these nights.")
            self._rows.append(reservation)

    def find(self, reservation_id: str) -> Reservation | None:
        return next((row for row in self._rows if row.id == reservation_id), None)

    def count_confirmed(self, room: Room, stay: DateRange) -> int:
        return sum(1 for row in self._rows
                   if row.status == ReservationStatus.CONFIRMED and row.blocks(room, stay))

    def lock_special_request(self, reservation_id: str) -> SpecialRequestState | None:
        row = self.find(reservation_id)
        if row is None:
            return None
        return SpecialRequestState(row.status, row.special_request, dict(row.version))

    def write_special_request(self, reservation_id: str, request_text: str | None, version: dict[str, int]) -> None:
        row = self.find(reservation_id)
        row.special_request = request_text
        row.version = dict(version)

    def keep_clash(self, reservation_id: str, kept: SpecialRequestState, other_text: str | None,
                   other_version: dict[str, int]) -> None:
        clash = (reservation_id, kept.text, kept.version, other_text, other_version)
        if clash not in self.clashes:  # the same tablet edit sent twice is one clash
            self.clashes.append(clash)


class InMemoryIdempotencyStore:
    """P11: keeps idempotency keys in a dictionary, the way InMemoryReservationStore keeps
    reservations in a list. The tests use it; the real app uses PostgresIdempotencyStore below."""

    def __init__(self) -> None:
        # key -> (request hash, reservation id once the booking is made)
        self._keys: dict[str, tuple[str, str | None]] = {}
        # Checking and adding under one lock is this store's version of the primary key:
        # two simultaneous claims cannot both succeed.
        self._lock = threading.Lock()

    def claim(self, key: str, request_hash: str) -> KeyClaim:
        with self._lock:
            if key in self._keys:
                stored_hash, stored_reservation_id = self._keys[key]
                return KeyClaim(False, stored_hash, stored_reservation_id)
            self._keys[key] = (request_hash, None)
            return KeyClaim(True)

    def complete(self, key: str, reservation_id: str) -> None:
        with self._lock:
            self._keys[key] = (self._keys[key][0], reservation_id)

    def release(self, key: str) -> None:
        # In PostgreSQL the rolled-back transaction removes the key; here it is explicit.
        with self._lock:
            self._keys.pop(key, None)

    def release_for(self, reservation_id: str) -> None:
        with self._lock:
            for key in [key for key, (_, made) in self._keys.items() if made == reservation_id]:
                del self._keys[key]


class ReservationsTables(DeclarativeBase):
    """The tables the Reservations module owns."""


class ReservationRow(ReservationsTables):
    """One row of the reservations table in db/init.sql."""
    __tablename__ = "reservations"
    id: Mapped[str] = mapped_column(primary_key=True)
    guest_name: Mapped[str]
    guest_email: Mapped[str]
    room: Mapped[str]
    check_in: Mapped[date]
    check_out: Mapped[date]
    status: Mapped[str]
    special_request: Mapped[str | None]  # P12c Step 5: NULL when the guest asked for nothing
    version: Mapped[dict] = mapped_column(JSONB)  # P12c Step 5: one counter per machine


class IdempotencyKeyRow(ReservationsTables):
    """P11: one row of the idempotency_keys table in db/init.sql. It is in ReservationsTables, on the
    same session as the reservations - which is what puts the key and the booking in one
    transaction. created_at is left out: PostgreSQL's DEFAULT now() fills it in."""
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    reservation_id: Mapped[str | None]


class PostgresReservationStore:
    """Keeps reservations in PostgreSQL. main.py creates one per request (a unit of work): it
    remembers the reservations it hands out, and save_changes writes their changes. From P11 the
    unit of work, not the store, decides whether the request's transaction commits."""

    def __init__(self, session: Session, rooms: list[Room]) -> None:
        self._session = session
        self._rooms = {room.number: room for room in rooms}
        self._loaded: list[tuple[ReservationRow, Reservation]] = []

    def count(self) -> int:
        return self._session.scalar(select(func.count()).select_from(ReservationRow))

    def has_overlap(self, room: Room, stay: DateRange) -> bool:
        return self._session.scalar(select(exists(self._holding(room, stay))))

    def next_reservation_id(self) -> str:
        # nextval never hands the same number to two callers, and it does not wait for, or roll
        # back with, the transaction that asked for it. That is exactly what an id needs.
        return f"R{self._session.scalar(text("SELECT nextval('reservation_ids')"))}"

    def save(self, reservation: Reservation) -> None:
        try:
            self._insert(reservation)
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != DEADLOCK_DETECTED:
                raise
            # P11: two bookings of the same room and nights INSERTing at the same moment can deadlock
            # inside the exclusion constraint, and PostgreSQL cancels one. The transaction is back at
            # the savepoint, before this INSERT, so running it once more is safe: this time it waits
            # for the other booking, then is refused (409) or goes through (201).
            self._insert(reservation)

    def _insert(self, reservation: Reservation) -> None:
        row = ReservationRow(id=reservation.id, guest_name=reservation.guest.name, guest_email=reservation.guest.email,
                             room=reservation.room.number, check_in=reservation.stay.check_in,
                             check_out=reservation.stay.check_out, status=reservation.status.value,
                             special_request=None, version={})
        try:
            # A SAVEPOINT, so a refused INSERT rolls back only this statement. Without it the whole
            # request's transaction would be poisoned and the unit of work could not commit it.
            with self._session.begin_nested():
                self._session.add(row)
                self._session.flush()  # INSERT now: the constraint answers here, not at commit
        except IntegrityError as error:
            if NO_OVERLAP_CONSTRAINT in str(error.orig):
                raise OverlapRejected(
                    f"{reservation.room.number} already has a confirmed reservation for these nights.") from error
            raise  # a duplicate id, or anything else: a real fault, not a double booking

    def find(self, reservation_id: str) -> Reservation | None:
        # One object per row in a transaction: asked twice, find hands back the same Reservation, so what
        # save_changes writes back is never decided by which of two copies happens to be written last.
        loaded = next((reservation for _, reservation in self._loaded if reservation.id == reservation_id), None)
        if loaded is not None:
            return loaded
        row = self._session.get(ReservationRow, reservation_id)
        if row is None:
            return None
        # P12c: every status is mapped - a Pending row loaded here must not be written back Confirmed.
        reservation = Reservation(row.id, Guest(row.guest_name, row.guest_email), self._rooms[row.room],
                                  DateRange(row.check_in, row.check_out), ReservationStatus(row.status))
        reservation.special_request = row.special_request
        reservation.version = dict(row.version)
        self._loaded.append((row, reservation))
        return reservation

    def count_confirmed(self, room: Room, stay: DateRange) -> int:
        confirmed = self._holding(room, stay).where(ReservationRow.status == ReservationStatus.CONFIRMED.value)
        return self._session.scalar(select(func.count()).select_from(confirmed.subquery()))

    def lock_special_request(self, reservation_id: str) -> SpecialRequestState | None:
        # FOR UPDATE: two edits of one booking at the same moment are compared one after the other,
        # each against what the other left - never both against the same old version.
        row = self._session.execute(text(
            "SELECT status, special_request, version FROM reservations WHERE id = :id FOR UPDATE"),
            {"id": reservation_id}).first()
        if row is None:
            return None
        return SpecialRequestState(ReservationStatus(row.status), row.special_request, dict(row.version))

    def write_special_request(self, reservation_id: str, request_text: str | None, version: dict[str, int]) -> None:
        self._session.execute(text(
            "UPDATE reservations SET special_request = :request, version = CAST(:version AS jsonb) WHERE id = :id"),
            {"request": request_text, "version": json.dumps(version), "id": reservation_id})

    def keep_clash(self, reservation_id: str, kept: SpecialRequestState, other_text: str | None,
                   other_version: dict[str, int]) -> None:
        # ON CONFLICT DO NOTHING: the tablet sending the same edit twice is still one clash.
        self._session.execute(text(
            "INSERT INTO clashes (reservation_id, kept_request, kept_version, other_request, other_version)"
            " VALUES (:id, :kept, CAST(:kept_version AS jsonb), :other, CAST(:other_version AS jsonb))"
            " ON CONFLICT DO NOTHING"),
            {"id": reservation_id, "kept": kept.text, "kept_version": json.dumps(kept.version),
             "other": other_text, "other_version": json.dumps(other_version)})

    def save_changes(self) -> None:
        """The end of the request: copy each loaded reservation's status to its row; SQLAlchemy writes what changed."""
        for row, reservation in self._loaded:
            row.status = reservation.status.value
        # P11: flush, not commit. The idempotency key shares this transaction, so the unit of work
        # in main.py commits the two together, or rolls the two back together.
        self._session.flush()

    @staticmethod
    def _holding(room: Room, stay: DateRange):
        # Reservations that hold this room - Pending or Confirmed - and share at least one night with the stay.
        return select(ReservationRow.id).where(
            ReservationRow.room == room.number, ReservationRow.status.in_([status.value for status in HOLDS_THE_ROOM]),
            ReservationRow.check_in < stay.check_out, stay.check_in < ReservationRow.check_out)


class PostgresIdempotencyStore:
    """P11: keeps idempotency keys in PostgreSQL, on the SAME session as PostgresReservationStore."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def claim(self, key: str, request_hash: str) -> KeyClaim:
        try:
            # A SAVEPOINT: in PostgreSQL a failed statement poisons the whole transaction, so without
            # it the SELECT below could not run.
            with self._session.begin_nested():
                self._session.add(IdempotencyKeyRow(key=key, request_hash=request_hash))
                self._session.flush()  # INSERT now: the primary key answers here
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) != UNIQUE_VIOLATION:
                raise  # anything else is a real fault, not a retry
            # Seen before. Rolling back to the savepoint has already forgotten the refused row.
            stored = self._session.execute(
                select(IdempotencyKeyRow.request_hash, IdempotencyKeyRow.reservation_id)
                .where(IdempotencyKeyRow.key == key)).first()
            if stored is None:
                # P12c: the key was there when the INSERT collided and is gone now - a saga decided
                # "not booked" and released it in between. So the key is free: claim it once more.
                with self._session.begin_nested():
                    self._session.add(IdempotencyKeyRow(key=key, request_hash=request_hash))
                    self._session.flush()
                return KeyClaim(True)
            return KeyClaim(False, stored.request_hash, stored.reservation_id)
        return KeyClaim(True)

    def complete(self, key: str, reservation_id: str) -> None:
        row = self._session.get(IdempotencyKeyRow, key)
        row.reservation_id = reservation_id
        self._session.flush()

    def release(self, key: str) -> None:
        row = self._session.get(IdempotencyKeyRow, key)
        if row is None:
            return
        self._session.delete(row)
        self._session.flush()

    def release_for(self, reservation_id: str) -> None:
        self._session.execute(text("DELETE FROM idempotency_keys WHERE reservation_id = :id"), {"id": reservation_id})
