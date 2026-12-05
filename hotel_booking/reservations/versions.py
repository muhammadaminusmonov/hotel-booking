"""P12c Step 5: one counter per machine, stored beside a booking - a version vector.

The hotel app is machine A. The front desk's tablet keeps its own copy of a booking when the Wi-Fi
drops, accepts changes there and counts them as machine B. When it reconnects, its edit arrives with
the version it was based on, and comparing the two versions counter by counter tells "you are behind"
from "you two changed it without seeing each other".
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from hotel_booking.reservations.domain import ReservationStatus

# This app's own name in a version. Two instances on one database are still one machine: they share
# one copy of every booking, so they share one counter.
MACHINE = "A"


class Comparison(Enum):
    SAME = "same"    # the edit saw exactly what is stored
    OLDER = "older"  # the edit missed a change that is stored: refuse it
    NEWER = "newer"  # the edit saw everything stored, and more
    CLASH = "clash"  # each side has a change the other never saw: keep both


def compare(based_on: dict[str, int], stored: dict[str, int]) -> Comparison:
    """Counter by counter; a machine missing from one side counts as 0 there."""
    machines = set(based_on) | set(stored)
    pairs = [(based_on.get(machine, 0), stored.get(machine, 0)) for machine in machines]
    if all(mine == theirs for mine, theirs in pairs):
        return Comparison.SAME
    if all(mine <= theirs for mine, theirs in pairs):
        return Comparison.OLDER
    if all(mine >= theirs for mine, theirs in pairs):
        return Comparison.NEWER
    return Comparison.CLASH


def advance(based_on: dict[str, int], stored: dict[str, int], machine: str = MACHINE) -> dict[str, int]:
    """The version after this machine accepts an edit: every change either side has seen, plus one."""
    merged = {name: max(based_on.get(name, 0), stored.get(name, 0)) for name in set(based_on) | set(stored)}
    merged[machine] = merged.get(machine, 0) + 1
    return dict(sorted(merged.items()))


@dataclass(frozen=True)
class SpecialRequestState:
    """What the store holds for one reservation's special request, read under a row lock."""
    status: ReservationStatus
    text: str | None
    version: dict[str, int]


@dataclass(frozen=True)
class SpecialRequestEdit:
    """What happened to one edit.

      Applied   the text and its new version are stored (also: the same edit sent again)
      Stale     the edit was based on an older version: nothing changed, read it again
      Clash     neither side saw the other: both are kept in clashes for the front desk
      Ahead     the edit claims changes from this machine that it never made: refused
      NotFound  no Confirmed reservation with this id
    """
    outcome: str
    text: str | None = None
    version: dict[str, int] | None = None
