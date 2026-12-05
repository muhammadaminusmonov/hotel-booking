# A clash, reported

Three edits to R101's special request, in this order:

| Edit | basedOn | Stored version then | Answer |
|---|---|---|---|
| Maya's phone: late checkout | {} | {} | 200, version {"A":1} |
| Maya's phone: early check-in | {} | {"A":1} | 409 VersionStale - her copy was older |
| The tablet: extra bed | {"B":1} | {"A":1} | 409 EditClash - both kept |

R101 still reads "late checkout". The clashes table has one row: R101 | late checkout | {"A": 1} |
extra bed | {"B": 1}. Sending the tablet's edit again did not add a second row.

With a timestamp instead of a version, the tablet's clock - 200 ms fast - would have made "extra bed"
look newer. It would have replaced "late checkout" with no error and no log line, and the front desk
would never have known Maya asked for a late checkout.
