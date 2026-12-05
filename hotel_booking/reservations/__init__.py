"""Reservations: who has which room for which nights. Owns the booking rule, from P11 the idempotency keys
that make a booking safe to retry, and from P12c the special request with its version vector."""
from hotel_booking.reservations.booking import (DEPOSIT_PER_NIGHT, BookingResult, BookingService, OverlapRejected,
                                                ReservationStore)
from hotel_booking.reservations.domain import DateRange, Guest, Reservation, ReservationStatus
from hotel_booking.reservations.idempotency import IdempotencyStore, KeyClaim
from hotel_booking.reservations.versions import MACHINE, SpecialRequestEdit

__all__ = ["BookingResult", "BookingService", "DEPOSIT_PER_NIGHT", "DateRange", "Guest", "IdempotencyStore",
           "KeyClaim", "MACHINE", "OverlapRejected", "Reservation", "ReservationStatus", "ReservationStore",
           "SpecialRequestEdit"]
