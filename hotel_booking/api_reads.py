"""P12: read your own writes. After a guest books or cancels, her reads go to the primary for a few
seconds, because the replica may not have her change yet. Everyone else keeps reading the replica.

The note lives in a cookie on the guest's side, not in this process: it comes back with her next
request to whichever instance answers it, and it ends with her session - open the site on another
device and she is a new reader, like everybody else.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable

from fastapi import Request
from fastapi.responses import Response

from hotel_booking.reservations import BookingService

COOKIE_NAME = "hotel-wrote-at"

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MS = timedelta(milliseconds=1)
# The latest time a cookie can name; anything larger is not a time this server wrote.
_LATEST_MS = (datetime.max.replace(tzinfo=timezone.utc) - _EPOCH) // _ONE_MS
# Digits only, and no more of them than _LATEST_MS has: int() would also take "+5", " 5" and "1_0".
_WHOLE_MS = re.compile(f"[0-9]{{1,{len(str(_LATEST_MS))}}}")


class ReadFrom(Enum):
    """The two databases a read can go to. The primary takes every write and always has the latest
    answer; the replica copies the primary a moment later and takes the reads that may be a moment old."""

    REPLICA = "replica"
    PRIMARY = "primary"


@dataclass(frozen=True)
class ReadAnswer:
    """What a read answered, and which database actually answered it: the wiring may send a read to
    the primary when the replica cannot be reached."""

    result: Response
    read_from: ReadFrom


# Runs one read on the database it was asked for. main.py decides what the two databases are.
ReadWork = Callable[[ReadFrom, Callable[[BookingService], Response]], ReadAnswer]


class ReadYourWrites:
    """Decides where a guest's read goes, from the cookie her last write left behind."""

    def __init__(self, now: Callable[[], datetime], window: timedelta) -> None:
        self._now = now
        self.window = window

    def remember(self, response: Response) -> None:
        """Called after a booking or a cancel has been saved on the primary."""
        wrote_at_ms = (self._now() - _EPOCH) // _ONE_MS
        response.set_cookie(COOKIE_NAME, str(wrote_at_ms), max_age=self.window // timedelta(seconds=1),
                            path="/", samesite="lax", httponly=True)

    def choose(self, request: Request) -> ReadFrom:
        """The primary while her note is younger than the window, the replica otherwise. A note this
        server cannot read is no note: the worst a forged cookie can do is send its own reads to the primary."""
        text = request.cookies.get(COOKIE_NAME)
        if text is None or not _WHOLE_MS.fullmatch(text) or int(text) > _LATEST_MS:
            return ReadFrom.REPLICA

        age = self._now() - (_EPOCH + timedelta(milliseconds=int(text)))
        return ReadFrom.PRIMARY if age < self.window else ReadFrom.REPLICA
