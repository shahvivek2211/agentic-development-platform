---
use: plan
when: unconfirmed_type    # only when no human chose the type in triage
---
# Skill: request types

A human normally confirms the type in Agentic Development Platform triage before the request reaches you (inbox-agent suggests it
first). Keep that type. Classify only requests that arrive without one: pick exactly one type; when unsure between
two, pick the one whose output the requester needs and say why in `findings`. If the confirmed type looks wrong,
keep it and say so under `open_questions` for the reviewer.

| Type | It is… | Output |
|---|---|---|
| **feature** | Something Product does not do yet (new screen, capability, integration, report). | Spec + tickets |
| **change** | Altering existing behaviour that works as designed (new field, rule tweak, wording, limit, default). | Impact note + tickets |
| **bug** | Existing behaviour that does not work as designed or documented (error, wrong result, crash, regression). | testing-agent reproduces → bug report + ticket |
| **question** | The requester wants information, not a change ("does Product…?", "how do I…?", "why does…?"). Normally sorted out in triage before it reaches you. | Answer, shown in Agentic Development Platform (nothing is sent) |

Signals:

- "It used to…", "since the last release", error messages, screenshots of failures → **bug**.
- "Can we also…", "it would be nice if…", "build like app X" → **feature** (or **change** if it only
  adjusts something that already exists — check the repo before deciding).
- A bug report that turns out to be designed behaviour → **question** (explain the behaviour) or
  **change** (if they want it to behave differently).

<!-- ✏️ Add Platform-specific examples of each type here. -->
