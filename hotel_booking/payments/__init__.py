"""Payments: the card company the hotel takes deposits through. Public contract: CardCompany, ChargeStatus
and RefundStatus.

P12c: the money is with a card company now - another company's system. It commits every charge and
refund at once and offers exactly two calls, each carrying a request id the hotel made. It will never
hold a transaction open for the hotel, so two-phase commit is off the table and the booking is a saga.
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Protocol


class ChargeStatus(Enum):
    CHARGED = "Charged"
    DECLINED = "Declined"
    # The card company did not answer: nothing is known about the money.
    UNAVAILABLE = "Unavailable"


class RefundStatus(Enum):
    REFUNDED = "Refunded"
    # The card company said no - the card is closed - and asking again will not change that.
    REFUSED = "Refused"
    UNAVAILABLE = "Unavailable"


class CardCompany(Protocol):
    """A request id the card company has seen is answered from its own record and never acted on twice,
    so the hotel may send the same call as often as it likes."""

    def charge(self, request_id: str, reservation_id: str, guest_email: str, amount: Decimal) -> ChargeStatus:
        """Takes the amount from the guest's card. Declined: nothing was taken, and this request id will
        always answer Declined."""
        ...

    def refund(self, request_id: str, charge_request: str, reservation_id: str, guest_email: str,
               amount: Decimal) -> RefundStatus:
        """Gives back what charge_request took. A charge the card company never received is voided
        instead, so it can never be taken later; that answers Refunded too - nothing is owed."""
        ...
