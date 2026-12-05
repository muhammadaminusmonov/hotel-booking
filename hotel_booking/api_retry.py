"""P11 Step 6: retrying without making the problem worse.

  backoff   wait longer after each failure - 100 ms, 200, 400 ... up to a 3200 ms ceiling
  jitter    wait a RANDOM time between 0 and that ceiling, so clients that failed together do not
            come back together and re-create the overload that caused the failure
  deadline  stop when the next wait would end past the moment the caller stops waiting

The deadline is measured on a clock started before the first attempt, so it counts the attempts as
well as the waits: an attempt that takes 5 s to fail uses 5 s of a 10 s deadline.

Retry only what might succeed next time (a timeout, a lost connection, a 503) - never a 400 or a
422: the request is wrong, and sending it again will be wrong again.
"""
from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

BASE_MS = 100
CEILING_MS = 3200

T = TypeVar("T")


def with_backoff(operation: Callable[[], T], deadline_ms: int,
                 wait: Callable[[int], int] | None = None,
                 sleep: Callable[[int], None] | None = None,
                 now: Callable[[], float] | None = None) -> T:
    """Runs operation until it returns without raising, or until the deadline.

    The last failure is re-raised, so a caller that ran out of time is told why. wait picks the
    pause for a ceiling, sleep takes it and now reads the clock in milliseconds; a test passes its
    own to count them instead of really waiting.
    """
    wait = wait or (lambda ceiling: random.randint(0, ceiling))  # full jitter: anywhere from 0 to the ceiling
    sleep = sleep or (lambda ms: time.sleep(ms / 1000))
    now = now or (lambda: time.monotonic() * 1000)  # a monotonic clock never jumps back

    start = now()
    ceiling = BASE_MS
    while True:
        try:
            return operation()
        except Exception:
            pause = wait(ceiling)
            # Ask BEFORE waiting: a wait that ends past the deadline is time spent on an answer
            # nobody will read.
            if now() - start + pause > deadline_ms:
                raise
            sleep(pause)
            ceiling = min(ceiling * 2, CEILING_MS)
