-- P12c: the card company's database - another company's system, standing in for the one that holds the
-- guests' money. The hotel only ever asks it to charge or refund. PostgreSQL runs this file once, when
-- the payments database is first created.

-- What each guest's card holds. Nobody may spend money they do not have, and a closed card takes and
-- gives nothing.
CREATE TABLE accounts (
    guest_email text          PRIMARY KEY,
    balance     numeric(10,2) NOT NULL CHECK (balance >= 0),
    closed      boolean       NOT NULL DEFAULT false
);

-- Every request the card company has decided, keyed by the request id the hotel made for it: c-R101 a
-- charge, r-R101 its refund. A request id it has seen is answered from here and never acted on twice.
--   charge    the money was taken
--   declined  it was not, and asked again the answer stays the same
--   refund    the money was given back
--   void      a refund arrived for a charge never received: that charge can never be taken now
CREATE TABLE charges (
    request_id     text          PRIMARY KEY,
    reservation_id text          NOT NULL,
    guest_email    text          NOT NULL,
    kind           text          NOT NULL CHECK (kind IN ('charge', 'declined', 'refund', 'void')),
    amount         numeric(10,2) NOT NULL CHECK (amount >= 0)
);

INSERT INTO accounts (guest_email, balance) VALUES
    ('maya@example.com', 500),
    ('omar@example.com', 500),
    ('nora@example.com', 500),
    ('ali@example.com', 100);

-- P10's tools/burst books as guest1R7@example.com ... guest15R8@example.com. They get accounts too,
-- so it still books.
INSERT INTO accounts (guest_email, balance)
SELECT format('guest%s%s@example.com', night, room), 500
FROM generate_series(1, 15) AS night, unnest(ARRAY['R7', 'R8']) AS room;
