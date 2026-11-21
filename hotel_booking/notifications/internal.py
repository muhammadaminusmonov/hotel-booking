from __future__ import annotations

import queue
import threading

from hotel_booking.notifications import Confirmation, NotificationCounts, NotificationSender


class EmailNotificationSender:
    """Simulated: counts the emails it would send and needs no network.

    send_seconds makes it as slow as a real mail server. P10 Step 1 turns it up to one second,
    which is how a 4 ms booking becomes a one-second request.
    """

    def __init__(self, send_seconds: float = 0) -> None:
        self.sent = 0
        self._send_seconds = send_seconds
        self._lock = threading.Lock()

    def send_confirmation(self, confirmation: Confirmation) -> None:
        if self._send_seconds:
            threading.Event().wait(self._send_seconds)
        with self._lock:
            self.sent += 1


class SmsNotificationSender:
    """Simulated, like the email sender."""

    def __init__(self) -> None:
        self.sent = 0

    def send_confirmation(self, confirmation: Confirmation) -> None:
        self.sent += 1


class QueuedNotificationSender:
    """Takes confirmations off the request and gives them to a background worker.

    It keeps the NotificationSender promise, so BookingService cannot tell the difference: the
    booking hands over a Confirmation and carries on. What changes is when the email is sent, and
    what happens when there are more of them than the worker can keep up with.

    The queue is bounded. When it is full a confirmation is refused and counted rather than waited
    for, because making the booking wait is the thing this class exists to stop. A refused
    confirmation is not a failed booking - the room is already the guest's - but it is not free
    either, and the rejected counter is what makes the cost visible instead of invisible.
    """

    def __init__(self, sender: NotificationSender, capacity: int = 10, workers: int = 1) -> None:
        self._sender = sender
        self._queue: queue.Queue[Confirmation] = queue.Queue(maxsize=capacity)
        self._lock = threading.Lock()
        self._accepted = 0
        self._rejected = 0
        self._completed = 0
        self._stopping = threading.Event()
        self._workers = [
            threading.Thread(target=self._drain, name=f"notifications-{number}", daemon=True)
            for number in range(workers)
        ]
        for worker in self._workers:
            worker.start()

    def send_confirmation(self, confirmation: Confirmation) -> None:
        """Put the confirmation on the queue, or count it as refused. Never waits, never raises."""
        try:
            self._queue.put_nowait(confirmation)
        except queue.Full:
            with self._lock:
                self._rejected += 1
            return
        with self._lock:
            self._accepted += 1

    def counts(self) -> NotificationCounts:
        with self._lock:
            return NotificationCounts(self._accepted, self._rejected, self._completed, self._queue.qsize())

    def close(self, drain: bool = True) -> None:
        """Stop the workers. With drain=True the queue is emptied first, so a clean shutdown owes
        nobody an email; without it, whatever is still queued dies with the process."""
        if drain:
            self._queue.join()
        self._stopping.set()
        for worker in self._workers:
            worker.join(timeout=5)

    def _drain(self) -> None:
        while not self._stopping.is_set():
            try:
                confirmation = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._sender.send_confirmation(confirmation)
                with self._lock:
                    self._completed += 1
            except Exception:
                # A confirmation that could not be sent is lost, and saying so is the point:
                # it stays counted as accepted but never completed, so accepted != completed
                # + queued, which is exactly the signal that work went missing.
                pass
            finally:
                self._queue.task_done()
