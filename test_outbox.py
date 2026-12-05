"""P12c Step 2: the outbox, the relay and the email service, with the database and the broker replaced by
lists - so the order of publish and mark, and what a second delivery does, can be checked without Docker."""
from __future__ import annotations

import unittest

from hotel_booking.notifications.broker import Delivery
from hotel_booking.notifications.email_service import handle
from hotel_booking.notifications.outbox import CONFIRMED_EVENT, Note, relay_one

# As PostgreSQL writes a jsonb value back: keys in its own order, a space after each colon and comma.
PAYLOAD = ('{"room": "R7", "checkIn": "2026-11-12", "checkOut": "2026-11-14", '
           '"guestEmail": "maya@example.com", "reservationId": "R101"}')


class ListOutbox:
    """The outbox table as a list. events records every call, in order, so a test can read the order."""

    def __init__(self, events: list[str]) -> None:
        self.notes = [Note(9001, CONFIRMED_EVENT, "R101", PAYLOAD)]
        self.sent: set[int] = set()
        self.events = events

    def lock_next_unsent(self) -> Note | None:
        return next((note for note in self.notes if note.id not in self.sent), None)

    def mark_sent(self, note_id: int) -> None:
        self.events.append(f"mark {note_id}")
        self.sent.add(note_id)


class ListBroker:
    def __init__(self, events: list[str]) -> None:
        self.published: list[int] = []
        self.events = events

    def publish(self, note: Note) -> None:
        self.events.append(f"publish {note.id}")
        self.published.append(note.id)

    def reconnect(self) -> None:
        pass


class Crash(Exception):
    """Stands in for the process dying: nothing after it runs."""


def crash(note_id: int) -> None:
    raise Crash(f"stopped after publishing note {note_id}")


class SetEmailLog:
    def __init__(self) -> None:
        self.handled: set[int] = set()

    def record(self, note_id: int, reservation_id: str) -> bool:
        if note_id in self.handled:
            return False
        self.handled.add(note_id)
        return True


class CountingSender:
    def __init__(self) -> None:
        self.sent = 0

    def send_confirmation(self, confirmation) -> None:
        self.sent += 1


class OutboxTests(unittest.TestCase):
    def test_the_relay_publishes_a_note_before_it_marks_it_sent(self) -> None:
        events: list[str] = []
        outbox, broker = ListOutbox(events), ListBroker(events)

        self.assertTrue(relay_one(outbox, broker, lambda note_id: None))
        self.assertFalse(relay_one(outbox, broker, lambda note_id: None), "nothing left to send")

        self.assertEqual(["publish 9001", "mark 9001"], events)

    def test_a_relay_that_dies_before_marking_publishes_the_note_again(self) -> None:
        events: list[str] = []
        outbox, broker = ListOutbox(events), ListBroker(events)

        with self.assertRaises(Crash):
            relay_one(outbox, broker, crash)  # published, then the process dies
        relay_one(outbox, broker, lambda note_id: None)  # the restarted relay finds it unsent

        self.assertEqual([9001, 9001], broker.published, "at least once: the note went out twice")
        self.assertEqual({9001}, outbox.sent)

    def test_a_note_handed_over_twice_sends_one_email(self) -> None:
        emails, sender = SetEmailLog(), CountingSender()
        note = Note(9001, CONFIRMED_EVENT, "R101", PAYLOAD)

        first = handle(Delivery("1796038504950-0", note), emails, sender)
        second = handle(Delivery("1796038505152-0", note), emails, sender)  # same note, a second entry

        self.assertEqual((True, False), (first, second))
        self.assertEqual(1, sender.sent)


if __name__ == "__main__":
    unittest.main()
