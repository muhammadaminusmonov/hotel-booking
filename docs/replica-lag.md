# How far behind the replica runs

Measured on my laptop, 2026-12-05: PostgreSQL 16, primary and one streaming replica on the same
machine (run directly, not in Docker - Docker is not installed on this laptop at the moment; the
replica was made with the same `pg_basebackup -R -X stream -S replica` that docker-compose.yml uses).

| Moment | replay_lag | bytes_behind |
| --- | --- | --- |
| Nothing happening | 9 ms | 0 |
| Straight after inserting 200 000 rows (run 1) | 1 ms (old) | 31 824 176 |
| One second later (run 1) | 49 ms | 0 |
| Straight after (run 2) | 49 ms (old) | 32 094 104 |
| One second later (run 2) | 50 ms | 0 |
| Straight after (run 3) | 16 ms (old) | 25 107 376 |
| One second later (run 3) | 36 ms | 0 |

Three more bursts, timed from COMMIT on the primary until the replica had the last row:
51, 42 and 43 ms.

Straight after a burst, replay_lag still showed an old figure: it is the lag of the last change the
replica has confirmed, not of the change it is still applying. **Right after a large write I trust
bytes_behind**: it is the distance between two positions in the same log, so it cannot be stale.

So a read sent to the replica within about 50 ms of a large write can miss it, and a read within a
millisecond or two of a single booking can too.

## When a machine stops

- **Experiment 1 - the replica stopped, asynchronous (as built):** reads fell back to the primary
  (`Hotel-Read-From: primary`, the app logged "The replica did not answer ... reading from the
  primary") and a booking still answered 201 in 3 ms. Bookings never needed the replica.
- **Experiment 2 - every commit waits for the replica (`synchronous_commit = remote_apply`), then
  the replica stopped:** Ali's booking got no answer at all (curl gave up after 10 s). On the primary
  the COMMIT sat in `wait_event = SyncRep`, and Ali had 0 visible bookings; the moment the replica
  started again the commit finished and Ali had 1 - a booking saved without the guest being told.

One single-row commit, timed with psql's `\timing` (both servers on one laptop, so no network):

| Setting | Time per commit |
| --- | --- |
| Do not wait for the replica (`local`) | 0.12 - 0.15 ms |
| Wait until the replica has it on disk (`on`) | 0.16 - 0.24 ms |
| Wait until the replica has applied it (`remote_apply`) | 0.21 - 0.22 ms |

Between two cities the wait would add a network round trip to every booking. The primary is back to
not waiting: `sync_state = async`.
