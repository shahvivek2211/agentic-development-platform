"""Microsoft Teams, meeting transcripts and the Excel intake sheet, read by inbox-agent.

(These used to be analyst-agent's intake. inbox-agent is now the single point of contact: she reads them, sorts each
item, and pushes the product work to Agentic Development Platform. Nothing here writes anything.)

| Source              | Class           | Graph endpoint                                                          |
|---------------------|-----------------|-------------------------------------------------------------------------|
| Teams channels      | ChannelSource   | /teams/{team}/channels/{channel}/messages (top-level posts)             |
| Teams chats         | ChatSource      | /me/chats (app mode: /users/{TEAMS_CHATS_USER}/chats) + /chats/{id}/messages |
| Meeting transcripts | MeetingSource   | /users/{id}/onlineMeetings/getAllTranscripts(...) + transcript content |
| Excel intake sheet  | ExcelSource     | /drives/{drive}/items/{item}/workbook/tables/{table}/rows               |

Each source returns `InboundItem`s that are not yet seen (`is_seen(source_key)`).
A chat conversation becomes ONE item per run (all new messages in that chat), so a request spread
over several short messages is read together. A meeting transcript becomes one item marked
extra["needs_extraction"]; inbox-agent splits it into separate asks.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from inbox_agent.config import Settings
from inbox_agent.models import InboundItem
from inbox_agent.sources.graph import GraphClient

log = logging.getLogger(__name__)

_TAG = re.compile(r"<[^>]+>")


def html_to_text(s: str) -> str:
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", s or "")
    return html.unescape(_TAG.sub("", s)).strip()


def vtt_to_text(vtt: str) -> str:
    """WebVTT transcript -> 'Speaker: line' text."""
    out = []
    for block in vtt.split("\n\n"):
        lines = [ln for ln in block.strip().splitlines() if ln and "-->" not in ln and ln.strip() != "WEBVTT"]
        for ln in lines:
            m = re.match(r"<v ([^>]+)>(.*?)(</v>)?$", ln)
            out.append(f"{m.group(1)}: {m.group(2)}" if m else ln)
    return "\n".join(o for o in out if not re.fullmatch(r"[0-9a-f-]{8,}(/\d+-\d+)?", o.strip()))


def _since(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def _user(m: dict) -> dict:
    return ((m.get("from") or {}).get("user")) or {}


def _is_post(m: dict) -> bool:
    return m.get("messageType") == "message" and not m.get("deletedDateTime")


class ChannelSource:
    """Top-level posts in the intake channel(s) (TEAMS_INTAKE_CHANNELS). People post there directly,
    or forward a message there with a "Send to intake" action (a Power Automate flow you set up)."""

    def __init__(self, s: Settings, graph: GraphClient):
        self.s, self.graph = s, graph

    def fetch(self, is_seen: Callable[[str], bool]) -> list[InboundItem]:
        items: list[InboundItem] = []
        since = _since(self.s.teams_lookback_hours)
        for team, channel in self.s.teams_channel_list:
            data = self.graph.get_json(f"/teams/{team}/channels/{channel}/messages", params={"$top": "50"})
            for m in data.get("value", []):
                created = _ts(m.get("createdDateTime", ""))
                if not _is_post(m) or (created and created < since):
                    continue
                key = f"teams_channel:{team}:{channel}:{m['id']}"
                if is_seen(key):
                    continue
                text = html_to_text((m.get("body") or {}).get("content", ""))
                items.append(InboundItem(
                    source="teams_channel", source_key=key, title=(m.get("subject") or text.split("\n", 1)[0])[:120] or "Teams post",
                    text=text, sender_name=_user(m).get("displayName", ""), received_at=m.get("createdDateTime", ""),
                    account=team, message_id=m["id"], thread_id=channel, web_url=m.get("webUrl", ""),
                ))
        return items


class ChatSource:
    """1:1 and group chats of the signed-in user (app mode: TEAMS_CHATS_USER). New messages of one chat
    in this run are read together as one conversation item."""

    def __init__(self, s: Settings, graph: GraphClient):
        self.s, self.graph = s, graph

    def _chats_path(self) -> str:
        if self.s.ms_auth_mode == "app":
            if not self.s.teams_chats_user:
                raise RuntimeError("Set TEAMS_CHATS_USER (whose chats inbox-agent reads) for app sign-in mode")
            return f"/users/{self.s.teams_chats_user}/chats"
        return "/me/chats"

    def fetch(self, is_seen: Callable[[str], bool]) -> list[InboundItem]:
        items: list[InboundItem] = []
        since = _since(self.s.teams_lookback_hours)
        params = {"$top": "50", "$expand": "lastMessagePreview", "$orderby": "lastMessagePreview/createdDateTime desc"}
        chats = self.graph.get_all(self._chats_path(), params=params, max_pages=2)
        for chat in chats:
            last = _ts(((chat.get("lastMessagePreview") or {}).get("createdDateTime")) or chat.get("lastUpdatedDateTime", ""))
            if last and last < since:
                continue
            data = self.graph.get_json(f"/chats/{chat['id']}/messages", params={"$top": "50"})
            msgs = [m for m in data.get("value", []) if _is_post(m) and (_ts(m.get("createdDateTime", "")) or since) >= since]
            new = [m for m in msgs if not is_seen(f"teams_chat:{chat['id']}:{m['id']}")]
            if not new:
                continue
            new = sorted(reversed(new), key=lambda m: m.get("createdDateTime", ""))  # Graph lists newest first
            lines = [f"{_user(m).get('displayName', 'Someone')}: {html_to_text((m.get('body') or {}).get('content', ''))}" for m in new]
            people = sorted({_user(m).get("displayName", "") for m in new} - {""})
            topic = chat.get("topic") or ("Chat with " + ", ".join(people) if people else "Teams chat")
            items.append(InboundItem(
                source="teams_chat", source_key=f"teams_chat:{chat['id']}:{new[-1]['id']}", title=topic[:120],
                text="\n".join(lines), sender_name=_user(new[0]).get("displayName", ""), received_at=new[0].get("createdDateTime", ""),
                account=chat["id"], message_id=new[-1]["id"], thread_id=chat["id"], web_url=chat.get("webUrl", ""),
                extra={"seen_keys": [f"teams_chat:{chat['id']}:{m['id']}" for m in new], "chat_type": chat.get("chatType", "")},
            ))
        return items


class MeetingSource:
    """Teams meeting transcripts of MEETINGS_ORGANIZERS. Each transcript is ONE item marked
    extra["needs_extraction"]; inbox-agent asks the model to split it into separate asks."""

    def __init__(self, s: Settings, graph: GraphClient):
        self.s, self.graph = s, graph

    def fetch(self, is_seen: Callable[[str], bool]) -> list[InboundItem]:
        items: list[InboundItem] = []
        start = _iso(_since(self.s.meetings_lookback_hours))
        for organizer in self.s.meeting_organizer_list:
            # ✏️ VERIFY against your tenant: getAllTranscripts needs OnlineMeetingTranscript.Read.All
            # (and, in app mode, a Teams application access policy for the organizer).
            path = f"/users/{organizer}/onlineMeetings/getAllTranscripts(meetingOrganizerUserId='{organizer}',startDateTime={start})"
            try:
                transcripts = self.graph.get_all(path)
            except Exception as e:  # noqa: BLE001 - one organizer failing must not stop the others
                log.warning("Could not list transcripts for %s: %s", organizer, e)
                continue
            for t in transcripts:
                key = f"meeting:{t.get('meetingId', '')}:{t['id']}"
                if is_seen(key):
                    continue
                url = t.get("transcriptContentUrl") or f"/users/{organizer}/onlineMeetings/{t['meetingId']}/transcripts/{t['id']}/content"
                vtt = self.graph.request("GET", url, params={"$format": "text/vtt"}).text
                items.append(InboundItem(
                    source="meeting", source_key=key, title=f"Meeting {t.get('createdDateTime', '')[:10]}", text=vtt_to_text(vtt),
                    sender_name=organizer, received_at=t.get("createdDateTime", ""), account=organizer, message_id=t["id"],
                    thread_id=t.get("meetingId", ""), extra={"needs_extraction": True},
                ))
        return items


class ExcelSource:
    """Rows in a table of a shared workbook (one row = one ask). Column names come from EXCEL_COL_*.
    A row whose content changes is read again."""

    def __init__(self, s: Settings, graph: GraphClient):
        self.s, self.graph = s, graph

    def fetch(self, is_seen: Callable[[str], bool]) -> list[InboundItem]:
        s = self.s
        base = f"/drives/{s.excel_drive_id}/items/{s.excel_item_id}/workbook/tables/{s.excel_table}"
        header = self.graph.get_json(f"{base}/headerRowRange")["values"][0]
        col = {str(h).strip().lower(): i for i, h in enumerate(header)}

        def cell(values: list, name: str) -> str:
            i = col.get(name.strip().lower())
            return str(values[i]).strip() if i is not None and i < len(values) else ""

        items: list[InboundItem] = []
        for row in self.graph.get_all(f"{base}/rows"):
            values = row["values"][0]
            title, desc = cell(values, s.excel_col_title), cell(values, s.excel_col_description)
            if not (title or desc):
                continue
            digest = hashlib.sha1(f"{title}\n{desc}".encode()).hexdigest()[:10]
            key = f"excel:{s.excel_item_id}:{row.get('index')}:{digest}"
            if is_seen(key):
                continue
            items.append(InboundItem(
                source="excel", source_key=key, title=title or desc[:120], text=desc or title,
                sender_name=cell(values, s.excel_col_requester), sender_email=cell(values, s.excel_col_requester_email),
                account=s.excel_item_id, message_id=str(row.get("index", "")),
            ))
        return items
