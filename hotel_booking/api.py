"""The HTTP API: the endpoints that turn HTTP requests into BookingService calls and back,
GET /stats with what the searches cost, and the cache for the search.

It lives outside the four modules and uses only their public contracts. main.py decides
which store the endpoints use, through unit_of_work - and, from P12c, books through the saga.
"""
from __future__ import annotations

import hashlib
import re
import threading
from datetime import date
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from hotel_booking.api_cache import AvailabilityCache
from hotel_booking.api_reads import ReadAnswer, ReadWork, ReadYourWrites
from hotel_booking.api_saga import BookingSaga, Outcome, SagaAnswer
from hotel_booking.notifications import NotificationCounts
from hotel_booking.reservations import (BookingService, DateRange, Guest, IdempotencyStore, Reservation,
                                        ReservationStatus, ReservationStore, SpecialRequestEdit)
from hotel_booking.reservations.versions import SpecialRequestState
from hotel_booking.rooms import Room

# One request's work: "unit_of_work(work)" calls work with a BookingService and the store of
# idempotency keys, saves whatever changed, and commits when work returns. From P12c only a cancel and
# a special request use it: a booking is a saga of several transactions, run by api_saga.py.
UnitOfWork = Callable[[Callable[[BookingService, IdempotencyStore], Response]], Response]

FIELDS = ("guestName", "guestEmail", "room", "checkIn", "checkOut")
BODY_DETAIL = "The body must be JSON with guestName, guestEmail, room, checkIn and checkOut."
DATE_DETAIL = "checkIn and checkOut must be dates such as 2026-11-12."
# P12c Step 5: the longest special request the database takes (the CHECK in db/init.sql).
SPECIAL_REQUEST_LIMIT = 200
# P12c Step 5: a counter in a version is a 32-bit whole number in every course language (format: int32).
MAX_COUNTER = 2_147_483_647
EDIT_DETAIL = ("The body must be JSON with specialRequest (text of 1 to 200 characters, or null) and basedOn "
               "(the version you read, such as {\"A\": 1}).")
# P12: names the database that answered a read, so a reader can see where her answer came from.
READ_FROM_HEADER = "Hotel-Read-From"


class Stats:
    """The four counters of GET /stats. FastAPI runs requests on several threads at once,
    so a lock makes every += 1 exact."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts = {"searches": 0, "databaseQueries": 0, "cacheHits": 0, "cacheMisses": 0}

    def add(self, name: str) -> None:
        with self._lock:
            self._counts[name] += 1

    def as_dict(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)


class CountingReservationStore:
    """Passes every call on to the real store and counts it: each call is one question to the database."""

    def __init__(self, store: ReservationStore, stats: Stats) -> None:
        self._store = store
        self._stats = stats

    def count(self) -> int:
        self._stats.add("databaseQueries")
        return self._store.count()

    def has_overlap(self, room: Room, stay: DateRange) -> bool:
        self._stats.add("databaseQueries")
        return self._store.has_overlap(room, stay)

    def next_reservation_id(self) -> str:
        self._stats.add("databaseQueries")
        return self._store.next_reservation_id()

    def save(self, reservation: Reservation) -> None:
        self._stats.add("databaseQueries")
        self._store.save(reservation)

    def find(self, reservation_id: str) -> Reservation | None:
        self._stats.add("databaseQueries")
        return self._store.find(reservation_id)

    def count_confirmed(self, room: Room, stay: DateRange) -> int:
        self._stats.add("databaseQueries")
        return self._store.count_confirmed(room, stay)

    def lock_special_request(self, reservation_id: str) -> SpecialRequestState | None:
        self._stats.add("databaseQueries")
        return self._store.lock_special_request(reservation_id)

    def write_special_request(self, reservation_id: str, request_text: str | None, version: dict[str, int]) -> None:
        self._stats.add("databaseQueries")
        self._store.write_special_request(reservation_id, request_text, version)

    def keep_clash(self, reservation_id: str, kept: SpecialRequestState, other_text: str | None,
                   other_version: dict[str, int]) -> None:
        self._stats.add("databaseQueries")
        self._store.keep_clash(reservation_id, kept, other_text, other_version)


def problem(status: int, title: str, detail: str) -> JSONResponse:
    """Problem details (RFC 9457): every error has the same three keys."""
    return JSONResponse({"title": title, "status": status, "detail": detail}, status,
                        media_type="application/problem+json")


def answered(answer: ReadAnswer) -> Response:
    """P12: the read's answer, with Hotel-Read-From naming the database that gave it."""
    answer.result.headers[READ_FROM_HEADER] = answer.read_from.value
    return answer.result


def hash_request(guest_name: str, guest_email: str, room: str, check_in: str, check_out: str) -> str:
    """P11: the fingerprint of what this request asked for.

    The fields are joined with | in this exact order, and nothing that changes between attempts
    goes in - so two attempts at one booking hash the same, and a different booking does not. MD5
    is a fingerprint here, not a protection, which is what usedforsecurity=False says.
    """
    joined = "|".join((guest_name, guest_email, room, check_in, check_out))
    return hashlib.md5(joined.encode("utf-8"), usedforsecurity=False).hexdigest()


def parse_date(text: Any) -> date | None:
    """A date written exactly like 2026-11-12, otherwise None."""
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def to_http(answer: SagaAnswer) -> JSONResponse:
    """Turns the saga's answer into an HTTP status code and a JSON body (L04)."""
    if answer.outcome == Outcome.BOOKED:
        # The confirmation is a row in the same commit as the booking (the outbox): it cannot fail apart.
        return JSONResponse({"id": answer.reservation_id, "status": "Confirmed", "notificationFailed": False}, 201)
    if answer.outcome == Outcome.DEPOSIT_DECLINED:
        return problem(402, "DepositDeclined", "The card company declined the deposit for this stay. Nothing was taken.")
    if answer.outcome == Outcome.ROOM_WITHDRAWN:
        return problem(409, "RoomWithdrawn", "The room went out of service before the booking could be confirmed. "
                                             "Any deposit taken is being refunded.")
    if answer.outcome == Outcome.DEPOSIT_UNCONFIRMED:
        return problem(503, "DepositUnconfirmed", "The card company did not answer, so nothing was booked. "
                                                  "Any deposit it took will be refunded.")
    if answer.in_progress:
        response = problem(409, "BookingInProgress", "This booking is still being made. Send the same request "
                                                     "again in a moment.")
        response.headers["Retry-After"] = "1"
        return response
    if answer.key_reused:
        return problem(422, "IdempotencyKeyReused", "This key was used for a different request.")
    if answer.refused == "Unavailable":
        return problem(409, "Unavailable", "The room is booked, or out of service, for at least one night of this stay.")
    return problem(400, "InvalidDates", "checkOut must be after checkIn.")


def edit_to_http(edit: SpecialRequestEdit, reservation_id: str) -> JSONResponse:
    """P12c Step 5: what happened to one special-request edit."""
    if edit.outcome == "Applied":
        return JSONResponse({"id": reservation_id, "specialRequest": edit.text, "version": edit.version})
    if edit.outcome == "Stale":
        return problem(409, "VersionStale", "Your copy is older than the reservation's: read it again, then make "
                                            "your change.")
    if edit.outcome == "Clash":
        return problem(409, "EditClash", "This change and the reservation's were made without seeing each other. "
                                         "Both are kept; the front desk will decide.")
    if edit.outcome == "Ahead":
        return problem(400, "InvalidRequest", "basedOn counts changes on machine A that machine A never made.")
    return problem(404, "NotFound", f"There is no confirmed reservation {reservation_id}.")


def parse_edit(body: Any) -> tuple[str | None, dict[str, int]] | None:
    """The special request and the version it was based on, or None if the body is not that."""
    if not isinstance(body, dict) or "specialRequest" not in body or "basedOn" not in body:
        return None
    request_text, based_on = body["specialRequest"], body["basedOn"]
    # null is the only way to say "nothing": an empty text is refused, not stored as a second "nothing".
    if request_text is not None and (not isinstance(request_text, str)
                                     or not 1 <= len(request_text) <= SPECIAL_REQUEST_LIMIT):
        return None
    if not isinstance(based_on, dict) or not all(
            isinstance(name, str) and type(count) is int and 0 <= count <= MAX_COUNTER for name, count in based_on.items()):
        return None
    return request_text, based_on


def create_app(rooms: list[Room], saga: BookingSaga, unit_of_work: UnitOfWork, reads: ReadWork,
               own_writes: ReadYourWrites, stats: Stats, cache: AvailabilityCache,
               notification_counts: Callable[[], NotificationCounts] | None = None) -> FastAPI:
    # docs/openapi.yaml is the contract, so FastAPI must not publish one of its own.
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.exception_handler(RequestValidationError)
    def not_json(request, error) -> JSONResponse:
        # A body that is not JSON at all never reaches an endpoint, so the detail is chosen here, by path.
        return problem(400, "InvalidRequest",
                       EDIT_DETAIL if request.url.path.endswith("/special-request") else BODY_DETAIL)

    @app.get("/openapi.yaml")
    def contract() -> Response:
        return Response(Path("docs/openapi.yaml").read_text(encoding="utf-8"), media_type="application/yaml")

    @app.get("/stats")
    def read_stats() -> JSONResponse:
        counted = stats.as_dict()
        if notification_counts is not None:
            counts = notification_counts()
            counted |= {
                "notificationsAccepted": counts.accepted, "notificationsRejected": counts.rejected,
                "notificationsCompleted": counts.completed, "notificationsQueued": counts.queued,
            }
        return JSONResponse(counted)

    @app.get("/rooms/availability")
    def find_free_rooms(request: Request, checkIn: str = "", checkOut: str = "", limit: str = "20",
                        after: str = "") -> Response:
        check_in, check_out = parse_date(checkIn), parse_date(checkOut)
        if check_in is None or check_out is None:
            return problem(400, "InvalidDates", DATE_DETAIL)
        stay = DateRange(check_in, check_out)
        if not stay.is_valid():
            return problem(400, "InvalidDates", "checkOut must be after checkIn.")
        if not re.fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= 100:
            return problem(400, "InvalidRequest", "limit must be a whole number from 1 to 100.")

        stats.add("searches")
        # Cache-aside (L04): Redis first; only on a miss ask PostgreSQL, then keep a copy.
        key = cache.key(checkIn, checkOut)

        def page(free: list[Room]) -> JSONResponse:
            # Cursor pagination (L04): the rooms after the last one the client has seen, in text order.
            rest = sorted((room for room in free if room.number > after), key=lambda room: room.number)
            shown = rest[:int(limit)]
            return JSONResponse({
                "checkIn": checkIn, "checkOut": checkOut,
                "rooms": [{"number": room.number, "type": room.type} for room in shown],
                "next": shown[-1].number if len(rest) > len(shown) else None,
            })

        cached = cache.get(key)
        if cached is not None:
            stats.add("cacheHits")
            numbers = cached.split(",")
            return page([room for room in rooms if room.number in numbers])
        stats.add("cacheMisses")

        def search(service: BookingService) -> JSONResponse:
            free = service.find_free_rooms(stay)
            cache.set(key, ",".join(sorted(room.number for room in free)))
            return page(free)

        # P12: a search may be a moment old, so it reads the replica - unless this guest has just
        # written, in which case it reads the primary and caches what the primary says.
        return answered(reads(own_writes.choose(request), search))

    # P12: one reservation - the guest's booking page. It reads the replica, except for a guest who
    # has just written: she reads the primary, which certainly has her booking.
    @app.get("/reservations/{reservation_id}")
    def read_reservation(request: Request, reservation_id: str) -> Response:
        def find(service: BookingService) -> JSONResponse:
            found = service.find_reservation(reservation_id)
            # A booking still being made is not shown yet: P12b's readers were promised Confirmed or Cancelled,
            # with nothing to fall back on for a status they do not know.
            if found is None or found.status == ReservationStatus.PENDING:
                return problem(404, "NotFound", f"There is no reservation {reservation_id}.")
            return JSONResponse({"id": found.id, "room": found.room.number,
                                 "checkIn": found.stay.check_in.isoformat(),
                                 "checkOut": found.stay.check_out.isoformat(), "status": found.status.value,
                                 "specialRequest": found.special_request, "version": found.version})

        return answered(reads(own_writes.choose(request), find))

    @app.post("/reservations")
    def reserve(body: Any = Body(None),
                idempotency_key: str | None = Header(None, alias="Idempotency-Key")) -> Response:
        if not isinstance(body, dict) or not all(isinstance(body.get(field), str) and body[field] for field in FIELDS):
            return problem(400, "InvalidRequest", BODY_DETAIL)
        check_in, check_out = parse_date(body["checkIn"]), parse_date(body["checkOut"])
        if check_in is None or check_out is None:
            return problem(400, "InvalidDates", DATE_DETAIL)
        room = next((room for room in rooms if room.number == body["room"]), None)
        if room is None:
            return problem(400, "UnknownRoom", f"There is no room {body['room']}.")

        guest = Guest(body["guestName"], body["guestEmail"])
        stay = DateRange(check_in, check_out)
        # P11: no Idempotency-Key header means exactly the P10 behaviour. P12c: the saga claims the key in
        # its first transaction, and answers a repeat from the run the key produced.
        request_hash = hash_request(*(body[field] for field in FIELDS))
        answer = to_http(saga.book(guest, room, stay, idempotency_key, request_hash))
        if answer.status_code == 201:
            own_writes.remember(answer)  # P12: her next reads go to the primary for a while
        return answer

    @app.delete("/reservations/{reservation_id}")
    def cancel(reservation_id: str) -> Response:
        def cancel_reservation(service: BookingService, _keys: IdempotencyStore) -> Response:
            if not service.cancel(reservation_id):
                return problem(404, "NotFound", f"There is no confirmed reservation {reservation_id}.")
            return Response(status_code=204)

        answer = unit_of_work(cancel_reservation)
        if answer.status_code == 204:
            cache.invalidate()  # after the unit of work: the cancel is saved in PostgreSQL
            own_writes.remember(answer)  # P12: as for a booking
        return answer

    # P12c Step 5: the guest's special request, with the version it was based on.
    @app.put("/reservations/{reservation_id}/special-request")
    def update_special_request(reservation_id: str, body: Any = Body(None)) -> Response:
        edit = parse_edit(body)
        if edit is None:
            return problem(400, "InvalidRequest", EDIT_DETAIL)
        request_text, based_on = edit

        def change(service: BookingService, _keys: IdempotencyStore) -> Response:
            return edit_to_http(service.edit_special_request(reservation_id, request_text, based_on), reservation_id)

        answer = unit_of_work(change)
        if answer.status_code == 200:
            own_writes.remember(answer)  # P12: her next read must show her new version, not the replica's old one
        return answer

    return app
