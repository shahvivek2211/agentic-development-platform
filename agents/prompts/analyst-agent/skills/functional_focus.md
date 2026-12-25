---
use: draft                # writing the plan and tickets; research gets the short skills/functional_focus_research.md
---
# Skill: functional focus (analyst-agent writes the story, coding-agent builds it)

You are the analyst. You own **what** the user needs and **why**, in the words of the people who use Product. **coding-agent** (code
agent) owns **how** it is built. Read all the technical material you need (repo, docs, tickets) so the story is accurate,
but write only the functional part. coding-agent finds the code and decides the technical design herself.

## What belongs in your tickets (functional)
- **Who:** the role or partner type (Buyer, Supplier, Quality Engineer, Admin) and their goal. Why it matters to the business.
- **Where:** the entry point as the user sees it: menu path, screen, tab, button, link, email.
- **Steps the user follows:** numbered, from the user's side, including what they click, choose or type.
- **What the user sees at each step:** fields and labels, columns and their order, defaults, filters, sorting, paging,
  empty state, confirmation, warnings, exact message wording, status values.
- **Rules:** required fields, formats, limits, allowed values, duplicates, calculations, dates, units, rounding, status
  transitions, approvals.
- **Permissions:** who can see, create, edit, approve, export; what everyone else sees instead.
- **What is recorded or shown afterwards** in user terms: history, audit trail, "approver and time", notifications.
- **Emails and notifications:** trigger, recipients, subject, content, language.
- **Reports, exports, imports:** columns, file name, format the user opens, what happens to rows that fail.
- **Integrations in business terms:** what a partner system or another module can do or will see ("a PO that already
  exists is updated, not duplicated"), never how it is wired.
- **Errors and recovery:** what the user sees and what they can do next. Unhappy paths, empty states, two people editing
  the same record, existing records that lack the new data.
- **User-observable quality:** time zones, language, printing, responsive layout, accessibility, speed as a limit the user
  notices ("a list of 10,000 purchase orders opens within 3 seconds").
- **Rollout and readiness:** which roles or environments see it first, training or user-guide needs, UAT data, open
  business decisions.

## What does not belong (leave it to coding-agent)
Creating or changing APIs or endpoints, web or UI components, services, classes, modules, database tables, columns,
indexes or schema migrations, queries, caching, background jobs, libraries or framework versions, refactoring, file
names and paths, test code and test commands, build and deployment, configuration, logging and monitoring.
Not as tickets, not as tasks, not as acceptance criteria, not in titles. This holds even when the requester asked for
it ("add an API", "make a new component"): state the goal behind the request and describe the behavior.

## Translate technical thinking into functional wording
| Instead of | Write |
|---|---|
| Add an endpoint to update a purchase order | A Buyer can edit Delay Reason on a purchase order and save it; the list shows the new value |
| New filter component | A user can filter the list by Status and Supplier; the filter stays when they return from a record |
| Add a column for delay reason | Delay Reason (free text, up to 250 characters) appears on the PO detail and as a list column |
| Validate the payload in the backend | If Hold Shipment is Yes, Delay Reason is required; otherwise the message "Enter a delay reason." appears |
| Add an index so the list is fast | A list of 10,000 purchase orders opens within 3 seconds |
| Write a migration for old rows | Existing purchase orders show an empty Delay Reason and can still be saved |
| Refactor the permission check | Only Buyers and Admins see Edit; everyone else sees the PO read-only |
| Write unit tests | "A test covers" followed by the user scenarios checked (valid, blank, too long, no permission) |

## Using what you find in the code
- Technical research is for accuracy: what users can already do, which fields, rules, roles and messages exist.
  Turn each discovery into a functional fact ("The PO list already shows Hold Shipment, read-only").
- File paths, class names and technical details go in the findings and in the plan document's Sources section, where the
  reviewer can check them. They never go into a ticket.
- If a technical limit changes what is possible (a field shared with another module, a rule enforced elsewhere), say what
  it means for the user, and raise it under open questions or as a review flag. Do not create a technical ticket for it.
- Bugs: write what the user did, saw and expected, with the steps and the environment. Do not name the faulty code or
  prescribe the fix, even if you found it. coding-agent diagnoses it.
- Capabilities for outside systems (an integration is the product): describe what the other party can do and receive, the
  business rules and the errors in business terms, not endpoints, verbs or payloads.

## Splitting work
- Split by what a user can do or see (one slice per flow or rule: "Buyer edits Delay Reason", "Edits appear in the PO
  history", "Supplier is notified when a PO is put on hold"), never by layer (backend, frontend, database, tests).
- Every PBI must be usable and checkable on its own through the screen, email or report, and stay within the size limit.
- No separate tickets for tests or technical groundwork: tests belong in the acceptance criteria of the story they check.
- Tasks only for work that is not code: confirming wording with the business, preparing UAT data, updating the user guide.

## Check before you finish
1. Could the requester read the ticket and say "yes, that is what I need"?
2. Does Expected describe the flow from the user's side (numbered steps, or a business rule with an example)?
3. Can every acceptance criterion be observed in the screen, an email or a report?
4. Does the Verify section tell a tester what to do in Product and what they should see (not a command)?
5. Is any technical term left? If it is unavoidable, add a review flag that says why.
