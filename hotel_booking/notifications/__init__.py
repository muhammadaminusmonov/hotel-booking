"""Notifications: telling guests what happened. Public contract: Confirmation, NotificationSender
and the four counters a queued sender publishes."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class Confirmation:
    """Notifications' own message: it no longer needs the Reservation class."""
    reservation_id: str
    guest_email: str
    room_number: str
    check_in: date
    check_out: date


class NotificationSender(Protocol):
    def send_confirmation(self, confirmation: Confirmation) -> None: ...


@dataclass(frozen=True)
class NotificationCounts:
    """What a queued sender has promised, refused, finished and still owes.

    Once nothing is in flight, accepted == completed + queued. If that ever fails to hold, work
    has been lost somewhere, and these counters are the only place it would show.
    """
    accepted: int
    rejected: int
    completed: int
    queued: int
