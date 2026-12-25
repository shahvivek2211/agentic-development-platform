"""Demo mode only: what inbox-agent "pushed" (so Triage is not empty) and a month of past decisions (so KPIs and the
Decided tab are not empty)."""

from __future__ import annotations

import random
from datetime import timedelta

from sqlalchemy import select

from factory_api.clients.demo_intake import DEMO_ITEMS
from factory_api.db.models import Decision, Event, IntakeRow, utcnow
from factory_api.schemas.views import IntakeBody
from factory_api.services.platform import Platform


def seed_intake(p: Platform) -> None:
    with p.sessions() as s:
        if s.scalars(select(IntakeRow).limit(1)).first():
            return
    for it in DEMO_ITEMS:
        body = IntakeBody(**{k: v for k, v in it.items() if k in IntakeBody.model_fields})
        res = p.intake(body)
        with p.sessions() as s:
            row = s.get(IntakeRow, res.id)
            row.created_at = row.updated_at = utcnow() - timedelta(minutes=it["minutes_ago"])
            row.received_at = row.created_at.isoformat()
            s.commit()


def seed_demo(p: Platform) -> None:
    seed_intake(p)
    rnd = random.Random(7)
    now = utcnow()
    with p.sessions() as s:
        if s.scalars(select(Decision).limit(1)).first():
            return
        n = 0
        for days_ago in range(1, 58, 2):  # plan reviews: some sent back first, then approved
            at = now - timedelta(days=days_ago, hours=rnd.randint(0, 6))
            rid = f"REQ-DEMO-{days_ago:02d}"
            first_ok = rnd.random() < (0.8 if days_ago < 30 else 0.7)
            wait = timedelta(minutes=rnd.randint(15, 90 if days_ago < 30 else 120))
            if not first_ok:
                s.add(Decision(approval_id=f"analyst:plan:{rid}", agent_id="analyst", kind="plan", request_id=rid, title=f"Review plan for {rid}",
                               verdict="sent_back", note="Split the work into smaller tickets.", by="Demo reviewer", requested_at=at - wait - timedelta(hours=2), at=at - timedelta(hours=2)))
            s.add(Decision(approval_id=f"analyst:plan:{rid}", agent_id="analyst", kind="plan", request_id=rid, title=f"Review plan for {rid}",
                           verdict="approved", by="Demo reviewer", requested_at=at - wait, at=at))
            n += 1
        for i in range(36):
            at = now - timedelta(days=rnd.uniform(0.2, 58))
            ok = rnd.random() < 0.9
            s.add(Decision(approval_id=f"iris:draft:demo{i:03d}", agent_id="iris", kind="draft", title=f"Send reply: demo message {i}",
                           verdict="approved" if ok else "sent_back", by="Demo reviewer", requested_at=at - timedelta(minutes=rnd.randint(2, 30)), at=at,
                           edit_ratio=rnd.choice([0.0, 0.0, 0.02, 0.05, 0.3]) if ok else None))
        s.add(Event(agent_id="analyst", event="Demo data loaded", result="Done", by="Agentic Development Platform"))
        s.commit()
