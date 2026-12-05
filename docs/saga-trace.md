# The booking as a saga

## Step 3: hold, charge, confirm

| Booking | Answer | saga_runs | Card company |
|---|---|---|---|
| R101, Maya, R7 | 201 | done, Booked | c-R101 charge 240.00 |
| R102, Ali, R7 | 402 (only 100 on his card) | compensated, DepositDeclined | c-R102 declined 0.00 |

Balances afterwards: Ali 100.00, Maya 260.00. Ali's R102 became Cancelled in the same transaction that
decided "not booked", so R7 was free again at once.

## Step 4: a later step refused

- Nora booked R8, 20-22 November, with HOTEL_CRASH_AFTER_CHARGE=1. The card company took 240 under
  c-R103, then the app died: Nora got no answer, R103 stayed Pending and the run stayed at room_reserved.
- While the app was down, R103 still held R8: an overlapping INSERT typed in psql was refused by the
  exclusion constraint.
- R8 taken out of service, Nora's card closed, app started:
  "Recovery: R103 was room_reserved, now stuck". The charge was asked again under c-R103 and answered
  from the card company's own record, so still one charge. R103 was Cancelled, and the refund r-R103 was
  refused because the card is closed.
- The in-tray (`SELECT * FROM saga_runs WHERE state NOT IN ('done', 'compensated')`) lists R103 with
  "refund r-R103 refused: the card is closed". Nora's balance is 260.00: **she is owed 240 EUR and a
  person has to pay it back some other way.** Nothing automatic will.
- Same crash with Maya's open card (R104): "Recovery: R104 was room_reserved, now compensated", refund
  r-R104 240.00 went through, Maya back to 260.00. R8 was put back in service afterwards.
