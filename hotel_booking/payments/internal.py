"""P12c: the card company - given to you whole, because in real life it is somebody else's code.

Read it for one idea: every call carries a request id, and the card company writes down what it decided
for that id in the same transaction as the money. Asked again, it answers from that record.
"""
from __future__ import annotations

import threading
from decimal import Decimal

from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError

from hotel_booking.payments import ChargeStatus, RefundStatus

# SQLSTATE classes that mean the card company could not be reached: 08 connection exception,
# 57 operator intervention (shutting down, starting up).
UNREACHABLE_CLASSES = ("08", "57")

# The guests' accounts, as db/payments.sql creates them.
STARTING_BALANCES = {
    "maya@example.com": Decimal(500),
    "omar@example.com": Decimal(500),
    "nora@example.com": Decimal(500),
    "ali@example.com": Decimal(100),
}


class RefundRefused(Exception):
    """Raised inside the refund's transaction to roll it back: the card cannot take the money."""


class InMemoryCardCompany:
    """The card company in a dictionary, for the demo, the race and the tests. Same answers as
    PostgresCardCompany: one decision per request id, a refund of nothing voids the charge id."""

    def __init__(self, balances: dict[str, Decimal], closed: set[str] | None = None) -> None:
        self.balances = dict(balances)
        self.closed = set(closed or ())
        self.charges: dict[str, tuple[str, Decimal]] = {}  # request id -> (kind, amount)
        self.calls: list[str] = []  # every call, in order: what a test reads
        self._lock = threading.Lock()

    def charge(self, request_id: str, reservation_id: str, guest_email: str, amount: Decimal) -> ChargeStatus:
        with self._lock:
            self.calls.append(f"charge {request_id}")
            if request_id in self.charges:
                return ChargeStatus.CHARGED if self.charges[request_id][0] == "charge" else ChargeStatus.DECLINED
            balance = self.balances.get(guest_email)
            if balance is None or balance < amount or guest_email in self.closed:
                self.charges[request_id] = ("declined", Decimal(0))
                return ChargeStatus.DECLINED
            self.balances[guest_email] = balance - amount
            self.charges[request_id] = ("charge", amount)
            return ChargeStatus.CHARGED

    def refund(self, request_id: str, charge_request: str, reservation_id: str, guest_email: str,
               amount: Decimal) -> RefundStatus:
        with self._lock:
            self.calls.append(f"refund {request_id}")
            if charge_request not in self.charges:
                self.charges[charge_request] = ("void", Decimal(0))
                return RefundStatus.REFUNDED
            if self.charges[charge_request][0] != "charge" or request_id in self.charges:
                return RefundStatus.REFUNDED
            if guest_email in self.closed:
                return RefundStatus.REFUSED
            self.balances[guest_email] += amount
            self.charges[request_id] = ("refund", amount)
            return RefundStatus.REFUNDED


class PostgresCardCompany:
    """The card company's database (the payments service in docker-compose.yml). Every call is one
    transaction on a connection of its own, committed before it answers - nothing waits for the hotel."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def charge(self, request_id: str, reservation_id: str, guest_email: str, amount: Decimal) -> ChargeStatus:
        try:
            with self._engine.begin() as connection:
                # 1. Claim the request id. Seen before: the answer is whatever was decided then.
                claimed = connection.execute(text(
                    "INSERT INTO charges (request_id, reservation_id, guest_email, kind, amount)"
                    " VALUES (:id, :reservation, :guest, 'charge', :amount)"
                    " ON CONFLICT (request_id) DO NOTHING RETURNING request_id"),
                    {"id": request_id, "reservation": reservation_id, "guest": guest_email, "amount": amount}).first()
                if claimed is None:
                    kind = connection.execute(text("SELECT kind FROM charges WHERE request_id = :id"),
                                              {"id": request_id}).scalar_one()
                    return ChargeStatus.CHARGED if kind == "charge" else ChargeStatus.DECLINED
                # 2. Take the money - only from an open card with enough on it.
                taken = connection.execute(text(
                    "UPDATE accounts SET balance = balance - :amount"
                    " WHERE guest_email = :guest AND NOT closed AND balance >= :amount"),
                    {"amount": amount, "guest": guest_email}).rowcount
                if taken == 0:
                    # A decline is a decision too, kept under the same id: asked again, it stays Declined.
                    connection.execute(text("UPDATE charges SET kind = 'declined', amount = 0 WHERE request_id = :id"),
                                       {"id": request_id})
                    return ChargeStatus.DECLINED
                return ChargeStatus.CHARGED
        except OperationalError as error:
            if not unreachable(error):
                raise
            return ChargeStatus.UNAVAILABLE

    def refund(self, request_id: str, charge_request: str, reservation_id: str, guest_email: str,
               amount: Decimal) -> RefundStatus:
        try:
            return self._refund(request_id, charge_request, reservation_id, guest_email, amount)
        except RefundRefused:
            return RefundStatus.REFUSED  # rolled back: no refund row, so the hotel still owes this money
        except OperationalError as error:
            if not unreachable(error):
                raise
            return RefundStatus.UNAVAILABLE

    def _refund(self, request_id: str, charge_request: str, reservation_id: str, guest_email: str,
                amount: Decimal) -> RefundStatus:
        with self._engine.begin() as connection:
            # 1. Void the charge id first. A row back means it was never charged - and now never
            #    will be: a charge still on its way meets this row and answers Declined.
            voided = connection.execute(text(
                "INSERT INTO charges (request_id, reservation_id, guest_email, kind, amount)"
                " VALUES (:id, :reservation, :guest, 'void', 0)"
                " ON CONFLICT (request_id) DO NOTHING RETURNING request_id"),
                {"id": charge_request, "reservation": reservation_id, "guest": guest_email}).first()
            if voided is not None:
                return RefundStatus.REFUNDED
            kind = connection.execute(text("SELECT kind FROM charges WHERE request_id = :id"),
                                      {"id": charge_request}).scalar_one()
            if kind != "charge":
                return RefundStatus.REFUNDED  # declined or already voided: nothing was taken
            # 2. Claim the refund's own id: seen before means it was already given back.
            claimed = connection.execute(text(
                "INSERT INTO charges (request_id, reservation_id, guest_email, kind, amount)"
                " VALUES (:id, :reservation, :guest, 'refund', :amount)"
                " ON CONFLICT (request_id) DO NOTHING RETURNING request_id"),
                {"id": request_id, "reservation": reservation_id, "guest": guest_email, "amount": amount}).first()
            if claimed is None:
                return RefundStatus.REFUNDED
            # 3. Give the money back - a closed card cannot take it.
            given = connection.execute(text(
                "UPDATE accounts SET balance = balance + :amount WHERE guest_email = :guest AND NOT closed"),
                {"amount": amount, "guest": guest_email}).rowcount
            if given == 0:
                raise RefundRefused(request_id)
            return RefundStatus.REFUNDED


def unreachable(error: OperationalError) -> bool:
    """A connection that never got an answer has no SQLSTATE; classes 08 and 57 are the server saying the
    same. Anything else - a deadlock, say - is a real fault, and the request answers 500."""
    state = getattr(error.orig, "sqlstate", None)
    return state is None or state[:2] in UNREACHABLE_CLASSES
