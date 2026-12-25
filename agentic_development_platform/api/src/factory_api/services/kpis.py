"""KPIs for the last 30 days vs the 30 days before. Every number has a definition, formula and parameters."""

from __future__ import annotations

from datetime import timedelta
from statistics import median

from sqlalchemy import select

from factory_api.adapters.analyst import AnalystAdapter
from factory_api.adapters.base import parse_ts
from factory_api.adapters.data import DataAgentAdapter
from factory_api.adapters.inbox import InboxAdapter
from factory_api.db.models import Decision, IntakeRow, utcnow
from factory_api.db.session import aware
from factory_api.schemas.views import Kpi, KpiGroup, KpisOut
from factory_api.services.platform import Platform


def fmt_dur(sec: float | None) -> str:
    if sec is None:
        return "—"
    m = round(sec / 60)
    if sec < 60:
        return f"{int(sec)} s"
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h"


def _trend(cur, prev, unit: str, better: str) -> tuple[str, bool | None]:
    if cur is None or prev is None:
        return "No earlier data", None
    diff = cur - prev
    if (unit == "pts" and abs(diff) < 0.5) or (unit == "sec" and abs(diff) < 30) or (unit == "count" and diff == 0):
        return "Same", None
    word = "Up" if diff > 0 else "Down"
    amount = f"{round(abs(diff))} pts" if unit == "pts" else fmt_dur(abs(diff)) if unit == "sec" else str(int(abs(diff)))
    return f"{word} {amount}", (diff > 0) == (better == "higher")


def _kpi(key, label, cur, prev, unit, better, how, definition, formula, params, source, better_text) -> Kpi:
    value = "—" if cur is None else f"{round(cur)}%" if unit == "pts" else fmt_dur(cur) if unit == "sec" else str(int(cur))
    trend, good = _trend(cur, prev, unit, better)
    return Kpi(key=key, label=label, value=value, trend=trend, trend_good=good, how=how, definition=definition, formula=formula,
               params=params, source=source, better=better_text)


def _windows():
    now = utcnow()
    return now - timedelta(days=30), now - timedelta(days=60), now


def _in(dt, lo, hi) -> bool:
    dt = aware(dt) if hasattr(dt, "tzinfo") else parse_ts(dt)
    return bool(dt and lo <= dt < hi)


def _pct(num: int, den: int):
    return None if den == 0 else num / den * 100


def compute(p: Platform) -> KpisOut:
    cur_lo, prev_lo, now = _windows()
    with p.sessions() as s:
        rows = list(s.scalars(select(Decision)).all())
        intake = [r for r in s.scalars(select(IntakeRow)).all() if r.triaged_at]

    def window(rs, lo, hi):
        return [r for r in rs if _in(r.at, lo, hi)]

    def first_per_request(rs):
        seen, out = set(), []
        for r in sorted(rs, key=lambda x: aware(x.at)):
            key = r.request_id or r.approval_id
            if key not in seen:
                seen.add(key)
                out.append(r)
        return out

    def wait_median(rs):
        vals = [(aware(r.at) - aware(r.requested_at)).total_seconds() for r in rs if r.requested_at]
        return median(vals) if vals else None

    groups: list[KpiGroup] = []
    for agent_id, a in p.adapters.items():
        spec = a.spec
        kp: list[Kpi] = []
        if isinstance(a, AnalystAdapter):
            plans = [r for r in rows if r.agent_id == agent_id and r.kind == "plan" and r.verdict != "dismissed"]  # dismissed = no longer relevant

            def first_time(lo, hi):
                firsts = [r for r in first_per_request(plans) if _in(r.at, lo, hi)]
                return _pct(sum(1 for r in firsts if r.verdict == "approved"), len(firsts))

            ready = p._safe(a.plan_ready_seconds, [])

            def med_ready(lo, hi):
                v = [sec for ts, sec in ready if _in(ts, lo, hi)]
                return median(v) if v else None

            kp.append(_kpi(f"{agent_id}:first", "Plans approved first time", first_time(cur_lo, now), first_time(prev_lo, cur_lo), "pts", "higher",
                           "Plans the Human approved without asking for rework",
                           "Share of analyst-agent's plans that a Human approved at the first review, without sending them back.",
                           "Plans approved at first review ÷ Plans reviewed × 100",
                           ["A plan counts once per request; a resubmission after “Rework” is not a new plan", "Only decisions made in Agentic Development Platform are counted",
                            "Counted by review date"], "Agentic Development Platform decisions", "Higher"))
            kp.append(_kpi(f"{agent_id}:ready", "Intake to plan ready", med_ready(cur_lo, now), med_ready(prev_lo, cur_lo), "sec", "lower",
                           "Median time from request record to plan in review",
                           "Median time from the request record being created to analyst-agent first submitting the plan for Human review.",
                           "Median of (First plan submitted − Request record created)",
                           ["Requests still being planned are left out", "Includes time waiting for stakeholder answers and for testing-agent on bugs", "Clock time, not business hours",
                            "Counted by plan submission date"], "analyst-agent's request history", "Lower"))
        elif isinstance(a, InboxAdapter):
            sent_reqs = [r for r in intake if r.category == "request" and r.status == "sent" and r.suggested_type]

            def kept(lo, hi):
                w = [r for r in sent_reqs if _in(r.triaged_at, lo, hi)]
                return _pct(sum(1 for r in w if r.type == r.suggested_type), len(w))

            def med_triage(lo, hi):
                v = [(aware(r.triaged_at) - aware(r.created_at)).total_seconds() for r in intake if _in(r.triaged_at, lo, hi)]
                return median(v) if v else None

            kp.append(_kpi(f"{agent_id}:kept", "Suggested type kept at triage", kept(cur_lo, now), kept(prev_lo, cur_lo), "pts", "higher",
                           "Requests sent to analyst-agent with the type inbox-agent suggested",
                           "Share of requests a Human sent to analyst-agent with the same type (feature, bug or change) that inbox-agent suggested.",
                           "Requests sent with inbox-agent's type ÷ Requests sent with a suggested type × 100",
                           ["Merged and dismissed requests are left out", "Requests logged with the form have no suggestion and are left out",
                            "Counted by triage date"], "Agentic Development Platform triage", "Higher"))
            kp.append(_kpi(f"{agent_id}:triage", "Time to triage", med_triage(cur_lo, now), med_triage(prev_lo, cur_lo), "sec", "lower",
                           "Median time from inbox-agent pushing an item to the first Human decision",
                           "Median time from an item reaching Triage to a Human sending, merging, dismissing or replying to it.",
                           "Median of (First triage decision − Item pushed by inbox-agent)",
                           ["Requests and emails both count", "Items still waiting are left out", "Clock time, not business hours",
                            "Counted by triage date"], "Agentic Development Platform triage", "Lower"))
        elif isinstance(a, DataAgentAdapter):
            scripts = [r for r in rows if r.agent_id == agent_id and r.kind == "script" and r.verdict != "dismissed"]

            def first_time_script(lo, hi):
                firsts = [r for r in first_per_request(scripts) if _in(r.at, lo, hi)]
                return _pct(sum(1 for r in firsts if r.verdict == "approved"), len(firsts))

            script_ready = p._safe(a.script_ready_seconds, [])

            def med_script_ready(lo, hi):
                v = [sec for ts, sec in script_ready if _in(ts, lo, hi)]
                return median(v) if v else None

            kp.append(_kpi(f"{agent_id}:first", "Scripts approved first time", first_time_script(cur_lo, now), first_time_script(prev_lo, cur_lo), "pts", "higher",
                           "Scripts the Human approved without asking for rework",
                           "Share of data-agent's scripts that a Human approved at the first review, without sending them back.",
                           "Scripts approved at first review ÷ Scripts reviewed × 100",
                           ["A script counts once per request; a resubmission after “Rework” is not a new script", "Only decisions made in Agentic Development Platform are counted", "Counted by review date"], "Agentic Development Platform decisions", "Higher"))
            kp.append(_kpi(f"{agent_id}:ready", "Request to script ready", med_script_ready(cur_lo, now), med_script_ready(prev_lo, cur_lo), "sec", "lower",
                           "Median time from request record to script in review",
                           "Median time from the request record being created to data-agent first submitting a script for Human review.",
                           "Median of (First script submitted − Request record created)",
                           ["Requests answered with findings only (no script) are left out", "Includes time waiting for answers to data-agent's questions", "Clock time, not business hours",
                            "Counted by script submission date"], "data-agent's request history", "Lower"))
        groups.append(KpiGroup(agent_id=agent_id, name=spec.name, kind=spec.kind, initial=spec.initial, kpis=kp))

    agents = p.agents()
    slots_total = sum(a.max_slots for a in agents if a.is_agent) or 1
    in_use = sum(len(a.tasks) for a in agents if a.is_agent)
    overall = [
        _kpi("all:slots", "Task slots in use (now)", in_use / slots_total * 100, None, "pts", "higher", f"{in_use} of {slots_total} agent task slots busy right now",
             "Share of agent task slots that are busy at this moment.", "Busy task slots ÷ (Agents × slots per agent) × 100",
             [f"Each agent has {p.settings.max_slots} slots", "Waiting for a Human still counts as busy", "Shared tools are left out", "A snapshot, so there is no trend yet"],
             "Agent task lists", "High, but not at 100%: a full queue means slow responses"),
        _kpi("all:wait", "Time waiting for a Human", wait_median(window(rows, cur_lo, now)), wait_median(window(rows, prev_lo, cur_lo)), "sec", "lower",
             "Median time an item waits in the approval queue",
             "Median time an item waits in the approval queue before a Human approves it, sends it back or answers it.",
             "Median of (Decision time − Approval requested)", ["Covers every approval type, including agent questions", "Clock time, not business hours", "Counted by decision date"],
             "Agentic Development Platform decisions", "Lower"),
        _kpi("all:decided", "Approvals decided", float(len(window(rows, cur_lo, now))), float(len(window(rows, prev_lo, cur_lo))) if window(rows, prev_lo, cur_lo) else None,
             "count", "higher", "Approvals, answers and send-backs", "Number of Human decisions made in the approval queue.", "Count of decisions",
             ["Approvals, send-backs and answers all count", "Counted by decision date"], "Agentic Development Platform decisions", "Neither; it shows how much Human review there is"),
    ]
    return KpisOut(overall=overall, by_agent=groups)
