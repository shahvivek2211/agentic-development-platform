"""data-agent, the data engineer agent: turns data asks into reviewed SQL (queries, functions, indexes, schema changes,
data fixes, migrations) for a person to review and run. data-agent only READS: she has no write login to any database.

Flow: request (from inbox-agent via Agentic Development Platform triage, or logged by a person) -> investigate (agent loop, READ-ONLY
account) -> one of:
  findings only   -> answer written, nothing changes
  script          -> draft SQL with rollback, checked by rules -> human review -> handed over; a person runs it
                       (a migration also gets a copy script a person runs)
  code bug        -> reported to Agentic Development Platform Triage (a human sends it to analyst-agent)
"""

__version__ = "0.1.0"
