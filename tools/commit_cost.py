"""P12b Step 4: what two-phase commit costs on your laptop.

The same small job - one row in the hotel database, one row in the payments database - done 200 times
each way, on scratch tables of its own:

  one after the other   INSERT, COMMIT in the hotel database; then INSERT, COMMIT in payments
  two-phase commit      INSERT in both; PREPARE TRANSACTION in both; the decision row;
                        COMMIT PREPARED in both

The two ways take turns, so a laptop that slows down halfway slows both alike. The first 20 of each
are a warm-up and are not counted. The scratch tables are dropped at the end; the hotel's own tables
are never touched.

  python tools/commit_cost.py          (HOTEL_DB_PORT and HOTEL_PAYMENTS_PORT if 5432 or 5434 is taken)
"""
from __future__ import annotations

import os
import time

import psycopg

ROUNDS = 200
WARM_UP = 20


def connect(port_variable: str, default_port: str, database: str) -> psycopg.Connection:
    # autocommit: every statement goes to the server as written, BEGIN and COMMIT included, so what
    # is timed is exactly the SQL below and nothing the driver adds.
    return psycopg.connect(host="localhost", port=int(os.getenv(port_variable, default_port)), dbname=database,
                           user="hotel", password="hotel", autocommit=True)


def one_after_the_other(hotel: psycopg.Connection, payments: psycopg.Connection, job: int) -> None:
    hotel.execute("BEGIN")
    hotel.execute("INSERT INTO cost_bookings VALUES (%s)", (job,))
    hotel.execute("COMMIT")
    payments.execute("BEGIN")
    payments.execute("INSERT INTO cost_payments VALUES (%s)", (job,))
    payments.execute("COMMIT")


def two_phase(hotel: psycopg.Connection, payments: psycopg.Connection, job: int) -> None:
    hotel.execute("BEGIN")
    hotel.execute("INSERT INTO cost_bookings VALUES (%s)", (job,))
    hotel.execute(f"PREPARE TRANSACTION 'cost-booking-{job}'")
    payments.execute("BEGIN")
    payments.execute("INSERT INTO cost_payments VALUES (%s)", (job,))
    payments.execute(f"PREPARE TRANSACTION 'cost-payment-{job}'")
    hotel.execute("INSERT INTO cost_decisions VALUES (%s, 'commit')", (job,))
    hotel.execute(f"COMMIT PREPARED 'cost-booking-{job}'")
    payments.execute(f"COMMIT PREPARED 'cost-payment-{job}'")


def forget_old_runs(connection: psycopg.Connection) -> None:
    # A run that was stopped halfway can leave a promise behind, and a promise holds its table: the
    # DROP TABLE below would wait for it forever. Undo any the last run left.
    for (gid,) in connection.execute("SELECT gid FROM pg_prepared_xacts WHERE gid LIKE 'cost-%'").fetchall():
        connection.execute(f"ROLLBACK PREPARED '{gid}'")


def summary(milliseconds: list[float]) -> tuple[float, float]:
    """The median and the 95th percentile: the time 190 of the 200 jobs stayed under."""
    ordered = sorted(milliseconds)
    middle = len(ordered) // 2
    median = (ordered[middle - 1] + ordered[middle]) / 2
    return median, ordered[int(len(ordered) * 0.95) - 1]


def main() -> None:
    hotel = connect("HOTEL_DB_PORT", "5432", "hotel")
    payments = connect("HOTEL_PAYMENTS_PORT", "5434", "payments")
    forget_old_runs(hotel)
    forget_old_runs(payments)
    hotel.execute("DROP TABLE IF EXISTS cost_bookings, cost_decisions")
    hotel.execute("CREATE TABLE cost_bookings (id int PRIMARY KEY)")
    hotel.execute("CREATE TABLE cost_decisions (id int PRIMARY KEY, decision text NOT NULL)")
    payments.execute("DROP TABLE IF EXISTS cost_payments")
    payments.execute("CREATE TABLE cost_payments (id int PRIMARY KEY)")

    timings: dict[str, list[float]] = {"one after the other": [], "two-phase commit": []}
    job = 0
    for turn in range(WARM_UP + ROUNDS):
        for name, run in (("one after the other", one_after_the_other), ("two-phase commit", two_phase)):
            job += 1
            started = time.perf_counter()
            run(hotel, payments, job)
            if turn >= WARM_UP:
                timings[name].append((time.perf_counter() - started) * 1000)

    hotel.execute("DROP TABLE cost_bookings, cost_decisions")
    payments.execute("DROP TABLE cost_payments")
    hotel.close()
    payments.close()

    print(f"Booking and deposit, {ROUNDS} times each way, after {WARM_UP} to warm up:")
    medians = {}
    for name, milliseconds in timings.items():
        median, slow = summary(milliseconds)
        medians[name] = median
        print(f"  {name:<20}  median {median:.1f} ms   95th percentile {slow:.1f} ms")
    extra = medians["two-phase commit"] - medians["one after the other"]
    print(f"Two-phase commit adds {extra:.1f} ms to the median booking.")


if __name__ == "__main__":
    main()
