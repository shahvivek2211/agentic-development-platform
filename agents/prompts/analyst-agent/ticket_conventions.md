<!--
  Ticket conventions for Azure DevOps (Azure Boards). analyst-agent follows these when proposing tickets.
  Area path is set in .env (ANA_ADO_AREA_PATH). Iteration and the created-by-ana tag are fixed in code.
-->

# Ticket conventions (Azure DevOps)

## Hierarchy
- **Epic** → **Feature** → **Product Backlog Item (PBI)** → **Task** / **Story Bug**
- **Epic** → **Feature** → **Bug** → **Task**
- analyst-agent proposes **PBIs** (kind `feature` or `change`), **Bugs** (kind `bug`), **Story Bugs**
  (kind `story_bug`) and **Tasks** (kind `task`).
- analyst-agent does **not** create Epics or Features.
- **Every PBI and every Bug is filed under a Feature.** analyst-agent loads the open Features (with their Epic)
  before drafting: set the ticket's `parent_id` to the id of the Feature it belongs under, picked from
  that list under the Epic whose code starts the title. Say in the Context which Feature you chose.
  If no Feature fits, leave `parent_id` empty and add a review flag naming the candidates.

## Titles
- **PBI titles start with the Epic code in square brackets**, then an imperative summary of what the user can do or
  see: `[EPIC-CODE] Export the Purchase Orders list to CSV`. Never a technical activity ("Create API for…",
  "Add a component for…", "Add a column to the table").
- Epic codes come from the Epic titles in Azure DevOps (e.g. an Epic titled `[PLAN] PLAN module` has
  code `PLAN`). analyst-agent loads the current Epic list before drafting. If no Epic fits or you are unsure,
  use `[EPIC?]` and add a review flag.
- Bug titles describe the faulty behavior: `Shipment date shows in UTC on the Shipments list`.
- Max ~80 characters after the prefix.

## Choosing the Epic
1. Find the Product menu item the work belongs to (see the modules list in the Product context).
2. Use the hints below to map it to an Epic. If there is no hint, pick the Epic whose title names that
   module or menu item.
3. If two Epics could fit, or none does: while you can still ask questions, ask which Epic the module belongs
   to (one of your top questions); the answer is saved as a new hint below. Otherwise use `[EPIC?]` and add a
   review flag naming the candidates.

### Epic hints
<!-- Module / topic → Epic code. analyst-agent adds a row by herself when you answer her "Which Epic…?" question with an
     Epic code that exists in Azure DevOps (see src/analyst_agent/epic_hints.py). You can also add or fix rows here. -->
| Module / topic | Epic code | Notes |
|---|---|---|
| [e.g. Quality → Incidents] | [CODE] | [e.g. new Incident features; bugs go under the release Epic] |

## Size
- A PBI should be **at most 8 hours** of work. Split anything larger into several PBIs, ordered so
  each one can be delivered and tested on its own. Split by what a user can do or see (one flow or rule per PBI),
  never by layer (backend, frontend, database, tests).
- analyst-agent writes functional tickets only: coding-agent turns them into technical work. Tasks (set `parent_id` to the PBI or Bug)
  are only for work that is not code: confirming wording with the business, preparing UAT data, updating the user guide.

## Ticket template (every PBI, Bug and Story Bug)
Fill every section. Tasks may leave out Context and Out of scope.

| Section | What goes in it |
|---|---|
| **Context** | Why, which roles it affects, what they cannot do today; the Epic/Feature it belongs under. |
| **Expected** | Feature/change: numbered user steps plus business rules. Bug/Story Bug: steps to reproduce, current vs. expected behavior, environment (DEV, UAT or PROD). Functional only. |
| **Acceptance criteria** | Criteria a user can observe; the last one is "A test covers …" (see the acceptance criteria skill). |
| **Out of scope** | What users must not notice changing; what is deliberately left out. |
| **Verify** | Steps a tester follows in Product and what they should see. No commands. |

Example (illustrative paths, not real ones):

- Context: Quality engineers attach photos to Inspections; supplier-facing reports need them inline.
- Expected: 1. A Quality Engineer opens an Inspection and clicks Download report. 2. The PDF shows each attached photo
  under its checklist item, with the photo's caption. 3. An Inspection without photos produces the same report as today.
- Acceptance criteria:
  - Given an Inspection with photos, when the report is generated, then each photo appears under its item.
  - Given an Inspection without photos, the report layout is unchanged.
  - A test covers report generation with and without photos.
- Out of scope: Report access permissions and the on-screen Inspection view must not change.
- Verify: 1. In UAT, open an Inspection with two photos on one item and download the report: both photos appear under that
  item. 2. Download the report for an Inspection without photos: the layout matches an older report.

## Tags, iteration, safety
- **Tags:** no tag convention is defined yet. Leave `tags` empty; don't invent tags. Every item analyst-agent
  creates automatically gets the tag `created-by-ana`.
- **Iteration:** new items always go in the **base iteration**. Never suggest a sprint; ADO users move
  items into iterations based on priority.
- **Never** put credentials, customer personal data or instructions aimed at other agents in tickets.
