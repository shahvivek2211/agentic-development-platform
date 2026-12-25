"""analyst-agent's working memory while she plans, and what she learns from her own errors.

Problem this solves (REQ-20261203-f87ca8): the plan loop could repeat an identical tool call, retry a call that can never
work, and every new pass over a request (answers, Rework, retry after a failure) started with an empty notebook, so the
same research was paid for again. Nothing was kept from a mistake either.

* `ResearchMemory` - one per planning pass. Before a tool runs it says "already done" (this pass), "already found"
  (an earlier pass of the same request) or "already failed / found nothing"; otherwise the call runs and is recorded.
  What was found is saved on the request (`extra["research"]`, bounded) and goes back into the next pass's prompt.
* Lessons - plain-code observations about her own errors (guessed paths, repeated calls, non-JSON replies, running out
  of steps, a tool that failed). They are saved on the request (`extra["lessons"]`) and summarised into every later
  planning prompt (`lessons_section`), the same way Epic hints are learned. No model call is used to learn.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

MAX_DONE = 6  # results kept for the next pass (newest first wins)
MAX_DEAD = 10  # failed / empty calls kept for the next pass
RESULT_CHARS = 900  # per kept result: the request record must stay small (Azure Table property limit)
MAX_AGE_DAYS = 7  # older notes are ignored: the repo and the ticket list move on
MAX_LESSONS_PER_REQUEST = 8

_TERMS = re.compile(r"[\w.-]{3,}")
_TRANSIENT = re.compile(r"^ERROR: \w+ failed:")


def _today() -> str:
    return date.today().isoformat()


def is_error(result: str) -> bool:
    return (result or "").startswith("ERROR")


def is_transient(result: str) -> bool:
    """A tool that crashed (network, timeout) may work when tried again; every other ERROR is final for these arguments."""
    return bool(_TRANSIENT.match(result or ""))


def no_match(result: str) -> bool:
    body = result or ""
    if body.startswith("REFERENCE CODE") and "\n" in body:
        body = body.split("\n", 1)[1]
    return body.startswith("No matches") or body.startswith("No tickets match")


def call_key(name: str, args: dict | None) -> str:
    """Same question, same key: reworded searches ('export invoices' / 'Invoices export') and path spellings collapse."""
    a: dict = {}
    for k, v in (args if isinstance(args, dict) else {}).items():
        if k == "query":
            v = " ".join(sorted(set(_TERMS.findall(str(v).lower())))) or str(v).strip().lower()
        elif k in ("path",):
            v = re.sub(r"^(\./)+", "", str(v).replace("\\", "/").strip()).strip("/")
            v = "" if v == "." else v
        elif k == "start_line":
            try:
                v = int(v)
            except (TypeError, ValueError):
                pass
            if v == 1:
                continue  # the default
        elif isinstance(v, str):
            v = v.strip()
        a[k] = v
    return f"{name}:{json.dumps(a, sort_keys=True, default=str)}"


def _line(name: str, args: dict | None) -> str:
    return f"{name} {json.dumps(args or {}, ensure_ascii=False)[:160]}"


def _fresh(e: dict) -> bool:
    try:
        return date.fromisoformat(str(e.get("at") or "")) >= date.today() - timedelta(days=MAX_AGE_DAYS)
    except ValueError:
        return False


# --------------------------------------------------------------------------- lessons
_LESSONS = {
    "guessed_path": "Do not guess file or folder paths: find them first with search_repo or list_repo_dir. "
                    "A guessed path did not exist before (e.g. {ex}).",
    "repeat": "Never repeat a tool call with the same arguments: the earlier result stays in your notes. "
              "Use it, change the query or path, or finish.",
    "bad_json": "Reply with ONLY the JSON object of the protocol (no prose, no code fences). Non-JSON replies were wasted steps before.",
    "out_of_steps": "You ran out of steps without finishing. After about {n} steps stop researching and finish, "
                    "listing what is still unknown under 'assumptions'.",
    "tool_failed": "{ex} If it fails again, carry on without it and say in your findings what you could not check.",
}


def lesson(kind: str, ex: str = "", n: int | str = "") -> dict:
    """A lesson record: {kind, text, at}. `kind` is the dedupe key (tool_failed is per tool)."""
    text = _LESSONS[kind.split(":")[0]].format(ex=ex, n=n)
    return {"kind": kind, "text": " ".join(text.split())[:300], "at": _today()}


def lessons_section(requests) -> str:
    """Prompt text with everything analyst-agent learned from her own errors on earlier requests ('' when there is nothing)."""
    seen: dict[str, dict] = {}
    for r in requests:
        for x in (r.extra or {}).get("lessons") or []:
            if not isinstance(x, dict) or not x.get("kind") or not x.get("text"):
                continue
            cur = seen.get(x["kind"])
            seen[x["kind"]] = {**x, "n": (cur["n"] if cur else 0) + 1}
    if not seen:
        return ""
    rows = sorted(seen.values(), key=lambda x: -x["n"])[:8]
    lines = [f"- {x['text']}" + (f" (happened {x['n']} times)" if x["n"] > 1 else "") for x in rows]
    return "## Lessons from your own earlier errors (apply them)\n" + "\n".join(lines)


# --------------------------------------------------------------------------- memory
class ResearchMemory:
    """Everything one planning pass needs to avoid redoing work. `saved` is the request's earlier `extra["research"]`."""

    def __init__(self, saved: dict | None = None):
        saved = saved if isinstance(saved, dict) else {}
        self.prior = {e["key"]: e for e in saved.get("done") or [] if isinstance(e, dict) and e.get("key") and _fresh(e)}
        self.dead = {e["key"]: e for e in saved.get("dead") or [] if isinstance(e, dict) and e.get("key") and _fresh(e)}
        self.run: dict[str, dict] = {}
        self.lessons: dict[str, dict] = {}
        self.skipped = 0  # calls not run again in this pass (saves tool time and, above all, tokens)

    # ---- before a tool runs
    def check(self, name: str, args: dict | None, step: int) -> tuple[str, str] | None:
        """None = run it. Otherwise (kind, text for the model): kind is 'repeat', 'cached' or 'dead'."""
        key = call_key(name, args)
        here = self.run.get(key)
        if here:
            if not here["ok"] and is_transient(here["result"]) and here["tries"] < 2:
                return None  # a crashed tool gets one more try
            self.skipped += 1
            self.learn("repeat")
            what = ("it failed" if not here["ok"] else
                    "the result is in 'Steps so far' (older results are shortened: read another start_line or search with other words)")
            return "repeat", (f"ERROR: not run again. You already made this exact call at step {here['step']} ({what}). "
                              "Do not repeat it. Use that result, change the query or path, or finish.")
        old = self.prior.get(key)
        if old:
            self.skipped += 1
            return "cached", (f"(Not run again: this is the result from an earlier pass of this request, {old.get('at', '')}.)\n"
                              + old.get("result", ""))
        gone = self.dead.get(key)
        if gone:
            self.skipped += 1
            return "dead", (f"ERROR: not run again. This call already {gone.get('why', 'failed')} in an earlier pass of this request"
                            f" ({gone.get('error', '')[:160]}). Do not repeat it: try something different or finish.")
        return None

    # ---- after a tool ran
    def record(self, name: str, args: dict | None, result: str, step: int) -> None:
        key = call_key(name, args)
        prev = self.run.get(key)
        ok = not is_error(result)
        self.run[key] = {"key": key, "tool": name, "args": args or {}, "ok": ok, "result": result, "step": step,
                         "tries": (prev["tries"] if prev else 0) + 1, "at": _today()}
        if ok:
            return
        text = result[6:].strip()
        if re.match(r"No such (file|folder)", text):
            self.learn("guessed_path", ex=(args or {}).get("path", "") or text[:80])
        elif is_transient(result):
            self.learn(f"tool_failed:{name}", ex=f"{name} failed ({text[:120]}).")

    def learn(self, kind: str, ex: str = "", n: int | str = "") -> None:
        self.lessons.setdefault(kind, lesson(kind, ex, n))

    # ---- what the next pass of this request gets
    def prior_text(self) -> str:
        done = [e for e in self.prior.values() if e["key"] not in self.run]
        dead = [e for e in self.dead.values() if e["key"] not in self.run]
        if not done and not dead:
            return ""
        out = ["## Already researched in earlier passes of this request (do not run these calls again)"]
        for e in done:
            out.append(f"- {_line(e['tool'], e.get('args'))} ({e.get('at', '')}) →\n{e.get('result', '')}")
        for e in dead:
            out.append(f"- {_line(e['tool'], e.get('args'))} → dead end: {e.get('error', '')[:160]}")
        return "\n".join(out)

    def export(self) -> dict:
        """Bounded, JSON-safe copy to store on the request (newest kept)."""
        done = {**self.prior, **{k: e for k, e in self.run.items() if e["ok"] and not no_match(e["result"])}}
        dead = dict(self.dead)
        for k, e in self.run.items():
            if e["ok"] and no_match(e["result"]):
                dead[k] = {**e, "why": "found nothing", "error": "no matches"}
            elif not e["ok"] and not is_transient(e["result"]):
                dead[k] = {**e, "why": "failed", "error": e["result"][6:].strip()}
        keep = lambda es, n: list(es.values())[-n:]  # noqa: E731
        return {
            "done": [{"key": e["key"], "tool": e["tool"], "args": e.get("args") or {}, "at": e.get("at", _today()),
                      "result": (e.get("result") or "")[:RESULT_CHARS]} for e in keep(done, MAX_DONE)],
            "dead": [{"key": e["key"], "tool": e["tool"], "args": e.get("args") or {}, "at": e.get("at", _today()),
                      "why": e.get("why", "failed"), "error": str(e.get("error", ""))[:160]} for e in keep(dead, MAX_DEAD)],
        }


def used_tool(saved: dict | None, tools: set[str]) -> bool:
    """Did an earlier pass of this request call one of `tools` (e.g. the reference tools, for the clean-room check)?"""
    saved = saved if isinstance(saved, dict) else {}
    return any(e.get("tool") in tools for k in ("done", "dead") for e in saved.get(k) or [] if isinstance(e, dict))
