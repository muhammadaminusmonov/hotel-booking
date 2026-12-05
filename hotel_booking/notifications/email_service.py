"""P12c Step 2: the email service. It reads notes from the broker and records the id of every note it
emails, so a note handed over twice is emailed once - unless the service stops between sending that email
and recording it."""
from __future__ import annotations

import threading
from typing import Protocol

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from hotel_booking.notifications import NotificationSender
from hotel_booking.notifications.broker import Delivery, RedisStreamBroker
from hotel_booking.notifications.outbox import describe, reconnect_quietly


class EmailLog(Protocol):
    """The email service's own record of the notes it has acted on - its inbox."""

    def record(self, note_id: int, reservation_id: str) -> bool:
        """True the first time this note id is recorded, False every time after."""
        ...


def handle(delivery: Delivery, emails: EmailLog, sender: NotificationSender) -> bool:
    """Sends the note's email unless this note was handled before. True if an email went out.

    The note id decides, not the broker's entry id: a note the relay published twice arrives as two
    entries with one note id, and must still be one email.
    """
    note = delivery.note
    if not emails.record(note.id, note.reservation_id):
        print(f"Note {note.id} again: already handled, no second email.", flush=True)
        return False
    sender.send_confirmation(note.confirmation())
    print(f"Email for {note.reservation_id} sent (note {note.id}).", flush=True)
    return True


class PostgresEmailLog:
    """The emails table, on one transaction of the email service's own connection."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record(self, note_id: int, reservation_id: str) -> bool:
        # The primary key answers: a row comes back only if this note id was not there yet.
        row = self._session.execute(
            text("INSERT INTO emails (note_id, reservation_id) VALUES (:note, :reservation)"
                 " ON CONFLICT (note_id) DO NOTHING RETURNING note_id"),
            {"note": note_id, "reservation": reservation_id}).first()
        return row is not None


class EmailService:
    """Reads the broker every 200 ms on its own connections, for as long as the app runs."""

    def __init__(self, engine: Engine, broker: RedisStreamBroker, sender: NotificationSender) -> None:
        self._engine = engine
        self._broker = broker
        self._sender = sender
        self._stopping = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="email-service", daemon=True).start()

    def stop(self) -> None:
        self._stopping.set()

    def pass_once(self) -> int:
        handled = 0
        for delivery in self._broker.read():
            with Session(self._engine) as session, session.begin():
                handle(delivery, PostgresEmailLog(session), self._sender)
            # Acknowledged only after the commit. Killed before this line, the note stays pending
            # with the broker and is handed back after the restart - and the emails table, not the
            # broker, decides whether that means a second email.
            self._broker.acknowledge(delivery)
            handled += 1
        return handled

    def _run(self) -> None:
        failing = False
        ready = False
        while not self._stopping.is_set():
            try:
                if not ready:
                    self._broker.ensure_group()
                    ready = True
                handled = self.pass_once()
            except Exception as error:
                if not failing:
                    print(f"Email service: {describe(error)} - trying again every second.", flush=True)
                failing = True
                ready = False
                reconnect_quietly(self._broker)
                self._stopping.wait(1)
                continue
            if failing:
                print("Email service: reading again.", flush=True)
                failing = False
            if not handled:
                self._stopping.wait(0.2)
