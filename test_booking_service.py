"""Tests that describe what the hotel booking app does.

The first six were written on the P03 code and still pass after the P04 refactoring.
P12c: a booking is a saga now, so the tests book through BookingSaga with an in-memory card company.
"""
import unittest
from datetime import date

from hotel_booking.api_saga import BookingSaga, HotelWork, InMemorySagaLog
from hotel_booking.notifications.internal import SmsNotificationSender
from hotel_booking.payments.internal import STARTING_BALANCES, InMemoryCardCompany
from hotel_booking.reservations import BookingService, DateRange, Guest
from hotel_booking.reservations.internal import InMemoryIdempotencyStore, InMemoryReservationStore
from hotel_booking.rooms import Room
from hotel_booking.rooms.internal import InMemoryFrontDesk

R7 = Room("R7", "Standard")
R8 = Room("R8", "Deluxe")
MAYA = Guest("Maya", "maya@example.com")
OMAR = Guest("Omar", "omar@example.com")
NORA = Guest("Nora", "nora@example.com")


def nov(check_in: int, check_out: int) -> DateRange:
    return DateRange(date(2026, 11, check_in), date(2026, 11, check_out))


class FakeNotificationSender:
    """A stand-in sender for tests: remembers what it would send, or fails on purpose."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[str] = []

    def send_confirmation(self, confirmation) -> None:
        if self.fail:
            raise RuntimeError("The mail server is down.")
        self.sent.append(confirmation.reservation_id)


def saga_for(service: BookingService) -> BookingSaga:
    keys, runs = InMemoryIdempotencyStore(), InMemorySagaLog()
    return BookingSaga(lambda work: work(HotelWork(service, keys, runs)), InMemoryCardCompany(STARTING_BALANCES))


def new_service(failing_sender: bool = False):
    """The only place that builds the service: after the refactoring it takes any sender."""
    store = InMemoryReservationStore()
    sender = FakeNotificationSender(failing_sender)
    service = BookingService([R7, R8], store, InMemoryFrontDesk(), sender)
    return saga_for(service), service, store, sender


class BookingServiceTests(unittest.TestCase):
    def test_maya_gets_r7_when_it_is_free(self):
        saga, _, _, _ = new_service()
        self.assertEqual("Accepted R101", str(saga.book(MAYA, R7, nov(12, 14))))

    def test_omar_is_refused_when_a_night_is_shared(self):
        saga, _, store, _ = new_service()
        saga.book(MAYA, R7, nov(12, 14))
        self.assertEqual("Unavailable", str(saga.book(OMAR, R7, nov(13, 15))))
        self.assertEqual(1, store.count())

    def test_nora_can_arrive_on_the_day_maya_leaves(self):
        saga, _, _, _ = new_service()
        saga.book(MAYA, R7, nov(12, 14))
        self.assertEqual("Accepted R102", str(saga.book(NORA, R7, nov(14, 16))))

    def test_check_out_must_be_after_check_in(self):
        saga, _, store, _ = new_service()
        self.assertEqual("InvalidDates", str(saga.book(OMAR, R8, nov(15, 15))))
        self.assertEqual(0, store.count())

    def test_cancelling_frees_the_room_again(self):
        saga, service, _, _ = new_service()
        saga.book(MAYA, R7, nov(12, 14))
        self.assertTrue(service.cancel("R101"))
        self.assertIn(R7, service.find_free_rooms(nov(12, 14)))

    def test_one_confirmation_per_accepted_booking(self):
        saga, _, _, sender = new_service()
        saga.book(MAYA, R7, nov(12, 14))
        saga.book(OMAR, R7, nov(13, 15))
        saga.book(NORA, R7, nov(14, 16))
        self.assertEqual(["R101", "R102"], sender.sent)

    def test_a_confirmation_that_cannot_be_written_fails_the_confirm_step(self):
        # P12c: the confirmation is part of the confirm step's transaction, so its failure is that
        # step's failure. In PostgreSQL the step rolls back and the run waits for the next start.
        _, service, _, _ = new_service(failing_sender=True)
        service.hold(MAYA, R7, nov(12, 14))
        with self.assertRaises(RuntimeError):
            service.confirm("R101")

    def test_sms_confirmations_need_no_change_to_booking_service(self):
        sms = SmsNotificationSender()
        service = BookingService([R7, R8], InMemoryReservationStore(), InMemoryFrontDesk(), sms)
        saga_for(service).book(MAYA, R7, nov(12, 14))
        self.assertEqual(1, sms.sent)


if __name__ == "__main__":
    unittest.main()
