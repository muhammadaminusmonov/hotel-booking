# What two-phase commit costs

Measured with `tools/commit_cost.py`: the same job - one row in each database - 200 times each way,
after 20 to warm up, two local PostgreSQL 16 servers on one MacBook (no Docker).

## With macOS's default disk flush

| Run | One after the other (median) | Two-phase commit (median) | Two-phase adds |
|-----|------------------------------|---------------------------|----------------|
| 1   | 0.2 ms                       | 0.3 ms                    | 0.2 ms         |
| 2   | 0.2 ms                       | 0.3 ms                    | 0.2 ms         |
| 3   | 0.2 ms                       | 0.3 ms                    | 0.2 ms         |

These are far below the course laptop's 5 and 13 ms because on macOS PostgreSQL's default
(`wal_sync_method = open_datasync`) only hands each write to the drive's cache - it does not wait for
the disk itself. So I ran it again with `wal_sync_method = fsync_writethrough` on both servers, which
makes every commit wait until the write is really on the disk (then set it back):

## With every write forced to the disk

| Run | One after the other (median) | Two-phase commit (median) | Two-phase adds |
|-----|------------------------------|---------------------------|----------------|
| 1   | 8.0 ms                       | 20.0 ms                   | 12.0 ms        |
| 2   | 8.8 ms                       | 21.0 ms                   | 12.1 ms        |
| 3   | 8.0 ms                       | 20.1 ms                   | 12.1 ms        |

Why about two and a half times: one after the other writes to disk twice (two commits). Two-phase
commit writes five times - two PREPAREs, the decision row, two COMMIT PREPAREDs - and each waits for
its own disk.

What the number does not show: for the whole 20 ms the room and the guest's money are locked, not for
a moment at the end. With the two databases in different cities, every one of those writes would also
wait for the network.
