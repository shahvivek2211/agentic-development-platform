"""Demo mode only: what inbox-agent "read" (pushed into Triage by services/seed.py), and the reply text DemoIris uses when a
Human clicks Draft reply. Keys match on iris_item_id."""

from __future__ import annotations

DEMO_ITEMS: list[dict] = [
    {"iris_item_id": "ITM-DEMO-01", "category": "request", "source": "outlook", "title": "Export FORM list to Excel",
     "summary": "Jordan asks for an Excel export of the FORM list with the filters on screen, for the weekly review.",
     "text": "Hello Alex\n\nCan we get an Export to Excel button on the FORM list? We copy the rows by hand every Monday for the weekly review.\n"
             "It should keep the filters we set on screen.\n\nRegards\nJordan",
     "requester": "Jordan Singh", "requester_email": "balram@example.com", "account": "user@platform.example",
     "suggested_type": "feature", "confidence": "high", "reason": "Asks for a capability the FORM list does not have.", "question": "",
     "can_draft_reply": True, "minutes_ago": 38},
    {"iris_item_id": "ITM-DEMO-02", "category": "request", "source": "teams_chat", "title": "PRICE approval email goes to the wrong approver",
     "summary": "Eric says PRICE approval emails go to the previous approver after the role change on Monday.",
     "text": "Sam Lee: the PRICE approval mail still goes to Casey\nSam Lee: she moved to Supplier Quality on Monday, it should go to me now",
     "requester": "Sam Lee", "suggested_type": "bug", "confidence": "medium",
     "reason": "Approval routing does not follow the updated role.",
     "question": "Is the approver taken from the role (then a bug) or set by hand per supplier (then a change)?",
     "can_draft_reply": False, "web_url": "https://teams.microsoft.com/l/chat/demo", "minutes_ago": 95},
    {"iris_item_id": "ITM-DEMO-03", "category": "request", "source": "meeting", "title": "Show supplier audit score on Partners page",
     "summary": "In the weekly sync, Raj asked to show each supplier's latest Supplier Audit score on the Partners page.",
     "text": "Show the latest Supplier Audit score next to each supplier on the Partners page, so buyers see it without opening the audit.",
     "requester": "Morgan Ellis", "suggested_type": "change", "confidence": "medium", "reason": "Asked in Weekly Product sync 2026-11-26",
     "question": "", "can_draft_reply": False, "minutes_ago": 300},
    {"iris_item_id": "ITM-DEMO-04", "category": "request", "source": "hubspot", "title": "CHANGE export misses attachments",
     "summary": "Example Company reports that the CHANGE export has no attachments since last week's release.",
     "text": "Hi team,\n\nSince last week the CHANGE export zip has no attachments, only the PDF summary. It used to include the drawings.\n\nThanks\nJamie",
     "requester": "Jamie Reed", "requester_email": "nina@example.com", "account": "457330157", "suggested_type": "bug",
     "confidence": "high", "reason": "'It used to include' the drawings: a regression.", "question": "", "can_draft_reply": True, "minutes_ago": 15},
    {"iris_item_id": "ITM-DEMO-07", "category": "request", "source": "outlook", "title": "Suppliers with no country on record",
     "summary": "Casey needs the list of active suppliers that have no country set, to fix before the audit.",
     "text": "Hi Alex\n\nCan someone pull the list of active suppliers in Product that have no country filled in? We need to correct them before "
             "the audit on Friday. Supplier name, ID and the buyer who owns it is enough.\n\nThanks\nCasey",
     "requester": "Casey Morgan", "requester_email": "priya@example.com", "account": "user@platform.example",
     "suggested_type": "data", "confidence": "high", "reason": "Asks for specific records from the database, not a screen or export in the product.",
     "question": "", "can_draft_reply": True, "minutes_ago": 28},
    {"iris_item_id": "ITM-DEMO-05", "category": "message", "source": "hubspot", "title": "Role access for new REVIEWER",
     "summary": "Robin asks for Supplier Quality access for a new REVIEWER, Drew.",
     "text": "Hello\n\nKind request to give Drew Parker (arjun@example.com) the REVIEWER role in Product. He joined today.\n\nRegards\nRobin",
     "requester": "Robin Lane", "requester_email": "kavya@example.com", "account": "457330157", "suggested_type": "",
     "confidence": "high", "reason": "An admin task, not product work.", "question": "", "can_draft_reply": True, "minutes_ago": 22,
     "reply": "Hello Robin\n\nDrew now has the REVIEWER role. Please ask him to check if he is able to access Product.\n\nRegards\nAlex"},
    {"iris_item_id": "ITM-DEMO-06", "category": "message", "source": "outlook", "title": "When do dashboards refresh?",
     "summary": "Sales asks when the Product dashboards refresh.",
     "text": "Hi Alex, quick one: when do the dashboards refresh each day?", "requester": "Sales team",
     "requester_email": "sales@example.com", "account": "user@platform.example", "suggested_type": "", "confidence": "high",
     "reason": "A question about how Product works.", "question": "", "can_draft_reply": True, "minutes_ago": 64,
     "reply": "Hello\n\nDashboards refresh daily at 06:00 and 18:00 IST.\n\nRegards\nAlex"},
]

SOURCE_LABELS = {"outlook": "Email (Outlook)", "hubspot": "Email (HubSpot)", "teams_channel": "Teams channel", "teams_chat": "Teams chat",
                 "meeting": "Teams meeting transcript", "excel": "Excel intake sheet"}


def demo_item(item_id: str) -> dict | None:
    return next((i for i in DEMO_ITEMS if i["iris_item_id"] == item_id), None)
