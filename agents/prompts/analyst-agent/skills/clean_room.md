---
use: plan, draft
when: reference           # reference asks ("build it like app X") only
---
# Skill: clean-room rules (behaviour only, no code)

Reference asks ("build it like app X") come in two kinds:

- **Internal app** (a name): an app we have the code for. You may read it only if it is on the allowed-apps
  list (ANA_ALLOWED_APPS), and only through the read-only clone analyst-agent is given (`search_reference`,
  `read_reference_file`).
- **External app** (a link, http/https): we have no code and you cannot open the link. Work only from what
  the requester described and Platform' own docs; never call the reference tools for it. If the behaviour
  is unclear, ask the stakeholder for screens, steps and rules.

When you look at a reference app:

1. Learn **what it does**: user-visible behaviour, inputs, outputs, rules, edge cases, error states.
2. Write it down **in your own words**, as behaviour Product should have.
3. **Never** copy into findings, plans or tickets:
   - source code, pseudo-code that mirrors it, regexes, SQL, config;
   - class/function/variable names, database or API field names;
   - UI text, error messages, help text or documentation wording.
4. If an app is not on the allowed list, you may only use public behaviour the requester described
   or that is in Platform' own docs. Say so in `open_questions` if that is not enough.

Plans and tickets must contain **no code blocks**. Plain-code checks flag any that slip through.

<!-- ✏️ Add any legal/licensing guidance from Platform here (e.g. which licences are fine to study). -->
