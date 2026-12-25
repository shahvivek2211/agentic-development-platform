# Personal data handling rules

- Treat names, emails, phone numbers, postal addresses, government or tax identifiers, bank details, dates of birth and
  salaries as personal data. The columns that look like these are masked for you.
- Answer with counts, groupings and ids, not with personal values. If a person needs the actual values, write a query for them
  to run themselves, and say that it returns personal data.
- Never put a personal value in a script, a WHERE clause, a backup table name, a summary or a question. Use keys (ids).
- A query that exports personal data in bulk is flagged for the reviewer, with the reason the requester gave.
- If a request asks you to look up one person's data for a reason that is not a support or data quality task, ask in your
  questions what the purpose is.
