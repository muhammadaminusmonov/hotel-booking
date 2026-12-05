from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Room:
    number: str
    type: str


class RoomCatalog(Protocol):
    """Rooms' public contract: which rooms the hotel sells. From P07 they come from a database."""

    def all(self) -> list[Room]: ...


class FrontDesk(Protocol):
    """P12c: the front desk knows which rooms are out of service today - a burst pipe, a broken lock.
    It is asked live, every time: a room can go out of service while a booking of it is being made."""

    def in_service(self, room: Room) -> bool: ...
