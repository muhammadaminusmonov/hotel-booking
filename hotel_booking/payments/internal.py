from __future__ import annotations

import threading
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from hotel_booking.payments import PaymentStatus

# SQLSTATE classes that mean the payments database could not be reached: 08 connection exception,
# 57 operator intervention (shutting down, starting up).
UNREACHABLE_CLASSES = ("08", "57")

# P12b: the four guests' accounts, as db/payments.sql creates them in the payments database.
STARTING_BALANCES = {
    "maya@example.com": Decimal(500),
    "omar@example.com": Decimal(500),
    "nora@example.com": Decimal(500),
    "ali@example.com": Decimal(100),
}


class InMemoryPaymentService:
    """The payments database in a dictionary, for the demo, the race and the tests.

    It has no transactions, like InMemoryReservationStore: a deposit taken for a booking that the
    store then refuses stays taken here. In PostgreSQL the unit of work rolls the two back together.
    """

    def __init__(self, balances: dict[str, Decimal]) -> None:
        self.balances = dict(balances)
        self.taken: dict[str, Decimal] = {}  # reservation id -> the deposit taken for it
        self._lock = threading.Lock()

    def take_deposit(self, reservation_id: str, guest_email: str, amount: Decimal) -> PaymentStatus:
        with self._lock:
            balance = self.balances.get(guest_email)
            if balance is None or balance < amount:
                return PaymentStatus.DECLINED
            self.balances[guest_email] = balance - amount
            self.taken[reservation_id] = amount
            return PaymentStatus.PAID


class PostgresPaymentService:
    """Takes deposits in the payments database, on the request's own session there.

    main.py creates one per request, as it does a PostgresReservationStore. Nothing here commits:
    the unit of work decides that, for both databases together.
    """

    def __init__(self, session: Session) -> None:
        self._session = session
        # P12b: the reservation this request took a deposit for. The unit of work reads it to know
        # that the request changed two databases, and names the two-phase commit after it.
        self.taken_for: str | None = None

    def take_deposit(self, reservation_id: str, guest_email: str, amount: Decimal) -> PaymentStatus:
        try:
            # Only an account with enough money matches, so a guest who cannot pay changes nothing.
            # The CHECK (balance >= 0) in db/payments.sql would refuse it too; this way it is an
            # answer rather than an error.
            taken = self._session.execute(
                text("UPDATE accounts SET balance = balance - :amount"
                     " WHERE guest_email = :email AND balance >= :amount"),
                {"amount": amount, "email": guest_email}).rowcount
            if taken == 0:
                return PaymentStatus.DECLINED
            self._session.execute(
                text("INSERT INTO payments (reservation_id, guest_email, amount) VALUES (:id, :email, :amount)"),
                {"id": reservation_id, "email": guest_email, "amount": amount})
        except OperationalError as error:
            # The payments database is stopped or stopped answering: nothing is known about the
            # money, so the booking must not go ahead. A connection that never got an answer has
            # no SQLSTATE; classes 08 and 57 are the server saying the same. Anything else - a
            # deadlock, say - is a real fault, and the request answers 500.
            state = getattr(error.orig, "sqlstate", None)
            if state is not None and state[:2] not in UNREACHABLE_CLASSES:
                raise
            return PaymentStatus.UNAVAILABLE
        self.taken_for = reservation_id
        return PaymentStatus.PAID
