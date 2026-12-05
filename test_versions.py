"""P12c Step 5: comparing two version vectors, counter by counter."""
from __future__ import annotations

import unittest

from hotel_booking.reservations.versions import Comparison, advance, compare


class VersionTests(unittest.TestCase):
    def test_an_edit_that_saw_exactly_what_is_stored_is_the_same(self) -> None:
        self.assertEqual(Comparison.SAME, compare({"A": 2, "B": 1}, {"A": 2, "B": 1}))

    def test_an_edit_that_missed_a_stored_change_is_older(self) -> None:
        self.assertEqual(Comparison.OLDER, compare({"A": 1, "B": 1}, {"A": 2, "B": 1}))

    def test_an_edit_that_saw_everything_and_more_is_newer_and_moves_this_machine_on(self) -> None:
        self.assertEqual(Comparison.NEWER, compare({"A": 1, "B": 1}, {"A": 1}))
        self.assertEqual({"A": 2, "B": 1}, advance({"A": 1, "B": 1}, {"A": 1}))

    def test_two_edits_that_never_saw_each_other_clash(self) -> None:
        # The tablet's {"B": 1} has no A at all: a machine missing from one side counts as 0 there.
        self.assertEqual(Comparison.CLASH, compare({"B": 1}, {"A": 1}))


if __name__ == "__main__":
    unittest.main()
