# The confirmation that was owed

## Step 1: P12b's app killed straight after the booking committed

- Maya booked R7 for 12-14 November: 201, R101. /stats said accepted 1, completed 0, so the email was
  still waiting in the queue in memory.
- `kill -9` on the app. After the restart R101 was Confirmed and Maya's balance was 260.00, but /stats
  was all zeros and no email ever went out.
- The only record that "Maya is owed an email" was in the dead process's memory. The booking survived,
  the promise to tell her about it did not.

## Step 2: the outbox

- Broker stopped, Maya booked: 201 anyway. Note 9001 sat in the outbox with sent = f, and the relay
  logged that the broker did not answer. Broker started again: the note was published, marked sent,
  and exactly one email went out.
- HOTEL_CRASH_BEFORE_MARK=1: the app died after publishing note 9002 and before marking it sent. After
  the restart the relay published 9002 a second time, so the stream held it twice (XLEN 3, XPENDING 0
  once both were handled). The email service sent one email and skipped the repeat, because its emails
  table already had note 9002.
- Publishing first and marking second means a crash can send a note twice but never lose it. The
  emails table is what turns "twice" into "once" for the guest.

Local run: the broker was the Redis stand-in on port 6381, saving to disk after every write.
