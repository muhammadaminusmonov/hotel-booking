-- The hotel booking app's tables. PostgreSQL runs this file once, when the database is first created.
-- Rooms owns the rooms table and Reservations owns the reservations table, so there is no foreign key
-- between them: each module keeps its own data (L03).

-- P09 Step 7: the overlap rule, enforced by PostgreSQL itself.
-- btree_gist lets a GiST index hold plain equality (room WITH =) next to a range test
-- (daterange WITH &&). Without it PostgreSQL refuses the constraint: gist has no
-- equality operator class for text on its own.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE rooms (
    number     text    PRIMARY KEY,
    type       text    NOT NULL,
    in_service boolean NOT NULL DEFAULT true   -- P12c Step 3: false while the front desk has it out of service
);

CREATE TABLE reservations (
    id              text  PRIMARY KEY,   -- R101, R102 ...: a second R101 is refused
    guest_name      text  NOT NULL,
    guest_email     text  NOT NULL,
    room            text  NOT NULL,
    check_in        date  NOT NULL,
    check_out       date  NOT NULL,
    -- P12c Step 3: Pending while the saga is still taking the deposit and asking the front desk.
    status          text  NOT NULL CHECK (status IN ('Pending', 'Confirmed', 'Cancelled')),
    -- P12c Step 5: what the guest asked for (NULL: nothing), and one counter per machine that changed it.
    special_request text  CHECK (char_length(special_request) BETWEEN 1 AND 200),
    version         jsonb NOT NULL DEFAULT '{}',
    CHECK (check_out > check_in),

    -- P12c Step 3: a Pending reservation holds the room too. PostgreSQL does not know what Pending
    -- means; this WHERE is where the app tells it.
    CONSTRAINT reservations_no_overlap EXCLUDE USING gist (
        room WITH =,
        daterange(check_in, check_out, '[)') WITH &&
    ) WHERE (status IN ('Pending', 'Confirmed'))
);

-- P09 Step 1: reservation ids come from here, not from counting the rows.
-- nextval never returns the same number twice, even to two transactions running at the same moment.
CREATE SEQUENCE reservation_ids START 101;

INSERT INTO rooms (number, type) VALUES ('R7', 'Standard'), ('R8', 'Deluxe');

-- P11 Step 2: one row per booking attempt a client has claimed.
-- key is the PRIMARY KEY, so a second request carrying it collides here rather than booking again.
CREATE TABLE idempotency_keys (
    key            text PRIMARY KEY,
    request_hash   text NOT NULL,
    reservation_id text,                -- R101, R102 ... filled in once the booking is made
    created_at     timestamptz NOT NULL DEFAULT now()   -- keys are deleted after 24 hours
);

-- P12 Step 1: the replica's place in the primary's memory. The primary keeps every change the
-- replica has not received yet, so a replica that was stopped for a while can catch up again.
SELECT pg_create_physical_replication_slot('replica');

-- P12c Step 2: the outbox. One row per note the hotel still owes the outside world, written in the same
-- transaction as the booking it is about. The relay publishes a row to the broker, then marks it sent.
-- The ids start at 9001, so the first note of the day is note 9001.
CREATE TABLE outbox (
    id             bigint      GENERATED ALWAYS AS IDENTITY (START WITH 9001) PRIMARY KEY,
    event          text        NOT NULL,             -- BookingConfirmed
    reservation_id text        NOT NULL,
    payload        jsonb       NOT NULL,             -- what the email service needs to write the email
    sent           boolean     NOT NULL DEFAULT false,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (reservation_id, event)                   -- one confirmation per reservation, however it is retried
);

-- P12c Step 2: the email service's record of the notes it has acted on. A note handed over a second
-- time finds its row here and sends nothing.
CREATE TABLE emails (
    note_id        bigint      PRIMARY KEY,
    reservation_id text        NOT NULL,
    sent_at        timestamptz NOT NULL DEFAULT now()
);

-- P12c Step 3: the saga's own record - one row per booking, written in the same transaction as each
-- step. A restarted app reads it to carry every unfinished booking on.
CREATE TABLE saga_runs (
    reservation_id text          PRIMARY KEY,
    state          text          NOT NULL CHECK (state IN ('room_reserved', 'charged', 'done',
                                                           'compensating', 'compensated', 'stuck')),
    guest_email    text          NOT NULL,
    amount         numeric(10,2) NOT NULL,
    charge_request text          NOT NULL,       -- c-R101: made once, sent unchanged on every retry
    refund_request text,                         -- r-R101 once a refund is owed
    outcome        text          CHECK (outcome IN ('Booked', 'DepositDeclined', 'RoomWithdrawn', 'DepositUnconfirmed')),
    note           text,                         -- why it is stuck, for the person reading the in-tray
    updated_at     timestamptz   NOT NULL DEFAULT now()
);

-- P12c Step 5: special requests that clashed - changed on two machines without either seeing the
-- other. Both are kept for the front desk; sending the same edit twice is still one row.
CREATE TABLE clashes (
    id             bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reservation_id text        NOT NULL,
    kept_request   text,
    kept_version   jsonb       NOT NULL,
    other_request  text,
    other_version  jsonb       NOT NULL,
    noticed_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (reservation_id, other_version, other_request)
);
