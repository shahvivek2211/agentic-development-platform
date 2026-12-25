---
use: draft
kinds: query, function
---
# How to write queries and functions

- Name every column you select; no SELECT *. Qualify columns with a table alias when more than one table is involved.
- Use explicit JOIN ... ON, never comma joins. Filter early. Use CTEs for readability, not to hide expensive steps.
- Dates: say the time zone you assume. Use half-open ranges (>= start AND < next_start).
- Check the plan (explain_query) of anything that reads a large table. Say in 'risks' if it needs an index you did not create.
- A query that will run on a schedule or in an app gets a header comment: purpose, parameters, owner.
- Functions: a header comment with purpose and parameters, one job per function, no side effects unless the request says so.
