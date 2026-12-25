---
use: draft                # writing the plan and tickets
---
# Skill: writing testable acceptance criteria

Every ticket needs acceptance criteria that testing-agent (testing) can check and coding-agent (code) can build to.

- One observable outcome per criterion. Use **Given / When / Then** when there is a flow:
  "Given an invoice in Draft, when the user clicks Approve, then its status becomes Approved and the
  approver and time are recorded."
- Concrete values: limits, formats, roles, error messages, time zones ("max 50 rows per page",
  "only Admins see the button").
- Cover the unhappy paths: invalid input, missing permission, empty state, duplicates, timeouts.
- Describe what the user can observe in the screen, an email or a report (or, for an outside system, the business
  result it receives). No file paths, module names, endpoints, tables or code: those are coding-agent's choices.
- Avoid untestable words: "fast", "user-friendly", "robust", "etc.", "as appropriate".
- 3–8 criteria per ticket. If you need more, split the ticket.
- **The last criterion is always a test:** "A test covers …" naming the user scenarios it checks
  (e.g. "A test covers export with zero, one and 1,000 rows"). Never name test files, commands or layers.
- For bugs: the first criterion is the fixed behavior for the exact repro steps; add one regression
  criterion for the nearest related behavior, and a test that reproduces the original bug.
