---
use: plan, draft
types: bug             # bug requests only
---
# Skill: Bug or Story Bug?
Search ticket history for the PBI that delivered the faulty behavior, then check its state:
- **Story Bug**: the PBI is **not yet marked completed by QA** (still in progress or in testing).
  File it under that PBI: set `parent_id` to the PBI's id.
- **Bug**: the PBI is **already completed**, or no related PBI exists. A Bug stands on its own under
  the Feature: set `parent_id` to that Feature's id (the Feature of the completed PBI, if you found it).
- If you can't tell which PBI it belongs to, propose a Bug and add a review flag.
