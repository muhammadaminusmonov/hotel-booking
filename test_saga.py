"""P12c Steps 3 and 4: the booking saga, with the card company, the front desk and saga_runs in memory -
so every path, including a crash between two steps, can be run without Docker."""
from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from hotel_booking.api_saga import BookingSaga, HotelWork, InMemorySagaLog, Outcome
from hotel_booking.payments.internal import STARTING_BALANCES, InMemoryCardCompany
from hotel_booking.reservations import BookingService, DateRange, Guest
from hotel_booking.reservations.internal import InMemoryIdempotencyStore, InMemoryReservationStore
from hotel_booking.rooms import Room
from hotel_booking.rooms.internal import InMemoryFrontDesk

R8 = Room("R8", "Deluxe")
NORA = Guest("Nora", "nora@example.com")
ALI = Guest("Ali", "ali@example.com")
STAY = DateRange(date(2026, 11, 20), date(2026, 11, 22))  # two nights: a deposit of 240


class CountingSender:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send_confirmation(self, confirmation) -> None:
        self.sent.append(confirmation.reservation_id)


class Crash(Exception):
    """Stands in for the app dying: nothing after it runs."""


class Hotel:
    """One hotel - store, keys, saga_runs, front desk, card company - shared by every saga built on it."""

    def __init__(self) -> None:
        self.store = InMemoryReservationStore()
        self.keys = InMemoryIdempotencyStore()
        self.runs = InMemorySagaLog()
        self.desk = InMemoryFrontDesk()
        self.card = InMemoryCardCompany(STARTING_BALANCES)
        self.sender = CountingSender()

    def saga(self, after_charge=lambda charge_request: None) -> BookingSaga:
        service = BookingService([R8], self.store, self.desk, self.sender)
        return BookingSaga(lambda work: work(HotelWork(service, self.keys, self.runs)), self.card, after_charge)

    def state(self, reservation_id: str = "R101") -> str:
        return self.runs.find(reservation_id).state


class SagaTests(unittest.TestCase):
    def test_a_booking_that_goes_well_ends_done_with_one_charge(self) -> None:
        hotel = Hotel()

        answer = hotel.saga().book(NORA, R8, STAY)

        self.assertEqual(Outcome.BOOKED, answer.outcome)
        self.assertEqual("done", hotel.state())
        self.assertEqual("Confirmed", hotel.store.find("R101").status.value)
        self.assertEqual({"c-R101": ("charge", Decimal(240))}, hotel.card.charges)
        self.assertEqual(["R101"], hotel.sender.sent)

    def test_a_declined_deposit_lets_the_room_go_and_frees_the_key(self) -> None:
        hotel = Hotel()

        answer = hotel.saga().book(ALI, R8, STAY, key="k-ali", request_hash="ali")

        self.assertEqual(Outcome.DEPOSIT_DECLINED, answer.outcome)
        self.assertEqual("compensated", hotel.state())
        self.assertEqual("Cancelled", hotel.store.find("R101").status.value)
        self.assertTrue(hotel.keys.claim("k-ali", "ali").claimed, "a later attempt with the key books afresh")

    def test_a_room_that_goes_out_of_service_is_refunded_and_let_go(self) -> None:
        hotel = Hotel()

        # Between the charge and the confirm, the front desk takes R8 out of service.
        answer = hotel.saga(after_charge=lambda request: hotel.desk.out_of_service.add("R8")).book(NORA, R8, STAY)

        self.assertEqual(Outcome.ROOM_WITHDRAWN, answer.outcome)
        self.assertEqual("compensated", hotel.state())
        self.assertEqual("Cancelled", hotel.store.find("R101").status.value)
        self.assertEqual(["charge c-R101", "refund r-R101"], hotel.card.calls)
        self.assertEqual(Decimal(500), hotel.card.balances["nora@example.com"], "charged, then given back")

    def test_a_refund_the_card_refuses_leaves_the_run_stuck_for_a_person(self) -> None:
        hotel = Hotel()

        def out_of_service_and_card_closed(request: str) -> None:
            hotel.desk.out_of_service.add("R8")
            hotel.card.closed.add("nora@example.com")

        answer = hotel.saga(after_charge=out_of_service_and_card_closed).book(NORA, R8, STAY)

        self.assertEqual(Outcome.ROOM_WITHDRAWN, answer.outcome, "the guest is told what was decided")
        self.assertEqual("stuck", hotel.state())
        self.assertEqual("refund r-R101 refused: the card is closed", hotel.runs.find("R101").note)
        self.assertEqual("Cancelled", hotel.store.find("R101").status.value, "the room does not wait for the money")
        self.assertEqual(Decimal(260), hotel.card.balances["nora@example.com"], "the 240 is still owed")

    def test_a_run_resumed_after_a_crash_charges_the_card_once(self) -> None:
        hotel = Hotel()

        def crash(request: str) -> None:
            raise Crash(request)

        with self.assertRaises(Crash):
            hotel.saga(after_charge=crash).book(NORA, R8, STAY)  # charged, then the app dies
        self.assertEqual("room_reserved", hotel.state(), "the run never heard about the charge")

        resumed = hotel.saga().resume_unfinished()  # the restarted app

        self.assertEqual([("R101", "room_reserved", "done")], resumed)
        self.assertEqual(["charge c-R101", "charge c-R101"], hotel.card.calls, "the same request id, sent again")
        self.assertEqual({"c-R101": ("charge", Decimal(240))}, hotel.card.charges, "and taken once")


if __name__ == "__main__":
    unittest.main()
