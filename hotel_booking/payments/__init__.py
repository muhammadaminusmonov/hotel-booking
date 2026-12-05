"""Payments: deposits and whether they were paid. Public contract: PaymentStatus and PaymentService."""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Protocol


class PaymentStatus(Enum):
    PAID = "Paid"
    DECLINED = "Declined"
    # P12b: the payments database did not answer, so nothing is known about the money.
    UNAVAILABLE = "Unavailable"


class PaymentService(Protocol):
    """P12b: a booking takes its deposit through it."""

    def take_deposit(self, reservation_id: str, guest_email: str, amount: Decimal) -> PaymentStatus:
        """Takes the deposit for one reservation from the guest's account.

        Declined when the guest has no account or not enough money in it; nothing is taken then.
        """
        ...
