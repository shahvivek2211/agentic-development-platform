"""analyst-agent, the analyst agent: turns incoming asks into reviewed plans and tickets, then hands off to coding-agent.

Flow: intake -> request record -> build the plan (agent loop) -> bug: testing-agent / question: inbox-agent /
feature or change: draft plan + tickets -> human review -> create tickets -> hand-off to coding-agent.
"""

__version__ = "0.1.0"
