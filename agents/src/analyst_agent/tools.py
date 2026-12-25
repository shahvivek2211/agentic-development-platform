"""Read-only tools the "Build the plan" loop can pick from (one per turn).

Every tool only reads. File tools are confined to their configured root folder (no `..`, no
absolute paths, no symlinks out). Reference code is only readable for apps on ANA_ALLOWED_APPS,
and its output is labelled so the model describes behaviour and never copies code (clean room).
Everything a tool returns is untrusted data.
"""

from __future__ import annotations

import inspect
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from analyst_agent.config import AnaSettings
from analyst_agent.workitems import WorkItemProvider

log = logging.getLogger(__name__)

TEXT_EXTS = {
    ".py", ".cs", ".ts", ".tsx", ".js", ".jsx", ".java", ".kt", ".go", ".rb", ".php", ".swift", ".sql",
    ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".xml", ".html", ".css", ".scss", ".cshtml",
    ".razor", ".csproj", ".sln", ".ini", ".cfg", ".env.example", ".graphql", ".proto",
}
SKIP_DIRS = {".git", "node_modules", "bin", "obj", "dist", "build", ".venv", "venv", "__pycache__", ".idea", ".vs"}
MAX_FILE_BYTES = 400_000


class ToolError(Exception):
    pass


def is_external_reference(ref: str) -> bool:
    """A reference ask names either an INTERNAL app (a subfolder of ANA_REFERENCE_CLONES_DIR that analyst-agent may read)
    or an EXTERNAL app given only by its link (http/https URL): no code access, behaviour only from what people say."""
    return (ref or "").strip().lower().startswith(("http://", "https://"))


def app_key(name: str) -> str:
    """How app names are compared: case ignored, and spaces, '-' and '_' are the same. So 'Supplier Portal',
    'supplier-portal' and 'SUPPLIER_PORTAL' are one app (clone folders are often named differently from the repo)."""
    return " ".join(re.sub(r"[\s_-]+", " ", name or "").casefold().split())


def allowed_app(s: AnaSettings, name: str) -> str | None:
    """The name as written on ANA_ALLOWED_APPS that `name` refers to, or None if it is not allowed."""
    key = app_key(name)
    return next((a for a in s.ana_allowed_app_list if app_key(a) == key), None) if key else None


def find_clone(s: AnaSettings, app: str) -> Path | None:
    """The app's clone: a folder directly inside ANA_REFERENCE_CLONES_DIR whose name matches the app (exact name
    first, then by app_key). Only direct subfolders are considered, so a name can never point outside the folder."""
    root = s.ana_reference_clones_dir
    if not root or not root.is_dir():
        return None
    folders = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")), key=lambda d: d.name)
    exact = next((d for d in folders if d.name == app), None)
    return exact or next((d for d in folders if app_key(d.name) == app_key(app)), None)


def reference_apps(s: AnaSettings) -> list[dict]:
    """Internal apps a reference ask may point at: every name on ANA_ALLOWED_APPS (as written), the clone folder
    found for it under ANA_REFERENCE_CLONES_DIR ("" if none) and whether it is cloned. Agentic Development Platform shows the
    cloned ones in the 'Log a request' dropdown."""
    out = []
    for a in s.ana_allowed_app_list:
        folder = find_clone(s, a)
        out.append({"name": a, "cloned": folder is not None, "folder": folder.name if folder else ""})
    return out


class LocalCorpus:
    """A read-only folder (repo clone, docs folder, reference clone)."""

    def __init__(self, root: Path, label: str):
        self.root = root.resolve()
        self.label = label

    def _safe(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"Path outside {self.label}: {rel}")
        return p

    def _files(self):
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for f in filenames:
                p = Path(dirpath) / f
                if p.suffix.lower() in TEXT_EXTS and not p.is_symlink():
                    yield p

    def list_dir(self, rel: str = ".", depth: int = 2, max_entries: int = 200) -> str:
        base = self._safe(rel or ".")
        if not base.is_dir():
            raise ToolError(f"No such folder in {self.label}: {rel}")
        lines: list[str] = []

        def walk(d: Path, level: int) -> None:
            for p in sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
                if len(lines) >= max_entries:
                    return
                if p.is_symlink() or p.name in SKIP_DIRS or p.name.startswith("."):
                    continue
                lines.append("  " * level + (p.name + "/" if p.is_dir() else p.name))
                if p.is_dir() and level + 1 < depth:
                    walk(p, level + 1)

        walk(base, 0)
        more = "\n…[more entries not shown; list a subfolder]" if len(lines) >= max_entries else ""
        return f"{self.label}/{rel.strip('/') or ''}\n" + "\n".join(lines) + more

    def _map_lines(self, folder: Path, level: int, depth: int, lines: list[str]) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            return
        for e in entries:
            if not e.is_dir(follow_symlinks=False) or e.name in SKIP_DIRS or e.name.startswith("."):
                continue
            try:
                sub = list(os.scandir(e.path))
            except OSError:
                continue
            files = sum(1 for x in sub if x.is_file(follow_symlinks=False))
            dirs = sum(1 for x in sub if x.is_dir(follow_symlinks=False) and x.name not in SKIP_DIRS and not x.name.startswith("."))
            more = f", {dirs} subfolders" if dirs and level + 1 >= depth else ""
            lines.append("  " * level + f"{e.name}/ ({files} files{more})")
            if level + 1 < depth:
                self._map_lines(Path(e.path), level + 1, depth, lines)

    def map(self, max_chars: int = 3500, depth: int = 3) -> str:
        """Folders only (with file counts), as deep as fits in `max_chars`. Gives analyst-agent the layout without a 200-entry listing."""
        text = ""
        for d in range(max(1, depth), 0, -1):
            lines: list[str] = []
            self._map_lines(self.root, 0, d, lines)
            text = "\n".join(lines)
            if len(text) <= max_chars:
                return text
        return text[:max_chars] + "\n…[map cut; list a folder for more]"

    def search(self, query: str, max_files: int = 8, max_lines_per_file: int = 4, scope: str = "") -> str:
        terms = [t.lower() for t in re.findall(r"[\w.-]{3,}", query)]
        if not terms:
            raise ToolError("query needs at least one word of 3+ characters")
        prefix = ""
        if scope and scope.strip() not in (".", "./", "/"):
            base = self._safe(scope)
            if not base.is_dir():
                raise ToolError(f"No such folder in {self.label}: {scope}")
            prefix = base.relative_to(self.root).as_posix().rstrip("/") + "/"
        scored = []
        for p in self._files():
            if prefix and not p.relative_to(self.root).as_posix().startswith(prefix):
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            low = text.lower()
            rel = p.relative_to(self.root).as_posix()
            score = sum(low.count(t) for t in terms) + 5 * sum(t in rel.lower() for t in terms)
            if score:
                hits = [
                    f"  {i}: {ln.strip()[:200]}"
                    for i, ln in enumerate(text.splitlines(), 1)
                    if any(t in ln.lower() for t in terms)
                ][:max_lines_per_file]
                scored.append((score, rel, hits))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            return f"No matches in {self.label} for: {query}"
        return "\n".join(f"{rel} (score {s})\n" + "\n".join(h) for s, rel, h in scored[:max_files])

    def read(self, rel: str, start_line: int = 1, max_lines: int = 200) -> str:
        p = self._safe(rel)
        if not p.is_file() or p.is_symlink():
            raise ToolError(f"No such file in {self.label}: {rel}")
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        start = max(1, int(start_line))
        chunk = lines[start - 1 : start - 1 + max_lines]
        return f"{rel} lines {start}-{start + len(chunk) - 1} of {len(lines)}\n" + "\n".join(
            f"{start + i}: {ln}" for i, ln in enumerate(chunk)
        )


@dataclass
class ToolSpec:
    name: str
    args: str
    description: str
    fn: Callable[..., str]


class Toolbox:
    def __init__(self, s: AnaSettings, workitems: WorkItemProvider | None):
        self.s = s
        self.workitems = workitems
        self.repo = LocalCorpus(s.ana_product_repo_path, "Product repo") if s.ana_product_repo_path else None
        self.docs = [LocalCorpus(p, f"docs:{p.name}") for p in s.ana_docs_path_list]
        self.used_reference = False  # set when reference code was read (clean-room check)
        self._map: str | None = None
        self.specs = self._build_specs()

    # ------------------------------------------------------------- tools
    def _need(self, corpus, what: str):
        if corpus is None:
            raise ToolError(f"{what} is not configured")
        return corpus

    def list_repo_dir(self, path: str = ".", depth: int = 2) -> str:
        return self._need(self.repo, "Product repo (ANA_PRODUCT_REPO_PATH)").list_dir(path, min(int(depth), 4))

    def search_repo(self, query: str, path: str = "") -> str:
        return self._need(self.repo, "Product repo (ANA_PRODUCT_REPO_PATH)").search(query, scope=path)

    def repo_map(self, max_chars: int) -> str:
        """Folder map of the Product repo for the planning prompt ('' when there is no repo or the map is switched off)."""
        if self.repo is None or max_chars <= 0:
            return ""
        if self._map is None:
            self._map = self.repo.map(max_chars)
        return self._map

    def read_repo_file(self, path: str, start_line: int = 1) -> str:
        return self._need(self.repo, "Product repo (ANA_PRODUCT_REPO_PATH)").read(path, start_line)

    def search_docs(self, query: str) -> str:
        if not self.docs:
            raise ToolError("Docs (ANA_DOCS_PATHS) are not configured")
        return "\n\n".join(f"[{d.label}]\n{d.search(query, max_files=5)}" for d in self.docs)

    def read_doc(self, path: str, start_line: int = 1) -> str:
        if not self.docs:
            raise ToolError("Docs (ANA_DOCS_PATHS) are not configured")
        source, _, rel = path.partition(":")
        for d in self.docs:
            if d.label == f"docs:{source}":
                return d.read(rel, start_line)
        return self.docs[0].read(path, start_line)

    def search_tickets(self, query: str) -> str:
        if not self.workitems:
            raise ToolError("Work item tool is not configured")
        found = self.workitems.search(query, top=10)
        if not found:
            return f"No tickets match: {query}"
        return "\n".join(f"#{w['id']} [{w.get('state', '')}] {w['title']} ({w.get('type', '')}) {w.get('url', '')}" for w in found)

    def read_ticket(self, id: str) -> str:
        """One existing work item in full: use it to build on a feature that is ticketed but not built yet."""
        if not self.workitems:
            raise ToolError("Work item tool is not configured")
        w = self.workitems.get(str(id).strip().lstrip("#"))
        if not w:
            return f"ERROR: no work item #{str(id).lstrip('#')} found. Use an id from search_tickets."
        rel = ", ".join(f"#{x['id']} ({x['rel']})" for x in w.get("related") or []) or "none"
        parts = [f"#{w['id']} [{w.get('state', '')}] {w['title']} ({w.get('type', '')}) {w.get('url', '')}",
                 f"Parent: {('#' + w['parent']) if w.get('parent') else 'none'}; linked: {rel}"]
        if w.get("description", "").strip():
            parts.append("Description:\n" + " ".join(w["description"].split())[:2500])
        if w.get("acceptance_criteria", "").strip():
            parts.append("Acceptance criteria:\n" + " ".join(w["acceptance_criteria"].split())[:1500])
        return "\n".join(parts)

    def list_reference_apps(self) -> str:
        if not self.s.ana_allowed_app_list or not self.s.ana_reference_clones_dir:
            return "No reference apps are allowed (ANA_ALLOWED_APPS / ANA_REFERENCE_CLONES_DIR empty)."
        present = [a["name"] for a in reference_apps(self.s) if a["cloned"]]
        return "Allowed reference apps with a local clone: " + (", ".join(present) or "(none cloned yet)")

    def _reference(self, app: str) -> LocalCorpus:
        if is_external_reference(app):
            raise ToolError("That is an external app (a link): there is no code to read. Use what the requester described.")
        name = allowed_app(self.s, app)
        if not name:
            raise ToolError(f"'{app}' is not on the allowed-apps list. Describe its behaviour from docs or ask a stakeholder.")
        folder = find_clone(self.s, name)
        if not folder:
            raise ToolError(f"No read-only clone for '{name}' under ANA_REFERENCE_CLONES_DIR")
        self.used_reference = True
        return LocalCorpus(folder, f"reference:{name}")

    _CLEAN_ROOM = "REFERENCE CODE (clean room: learn BEHAVIOUR only; never copy code, names or text into the plan)\n"

    def search_reference(self, app: str, query: str) -> str:
        return self._CLEAN_ROOM + self._reference(app).search(query)

    def read_reference_file(self, app: str, path: str, start_line: int = 1) -> str:
        return self._CLEAN_ROOM + self._reference(app).read(path, start_line)

    # ------------------------------------------------------------- registry
    def _build_specs(self) -> dict[str, ToolSpec]:
        specs = [
            ToolSpec(
                "list_repo_dir", '{"path": str, "depth": int}',
                "List folders/files in the Product repo (start with path '.' to learn the layout).", self.list_repo_dir,
            ),
            ToolSpec("search_repo", '{"query": str, "path": str (optional)}',
                     "Keyword search over the Product repo (read-only). Give a few key words, not a sentence. "
                     "'path' limits the search to one folder (e.g. the frontend).", self.search_repo),
            ToolSpec("read_repo_file", '{"path": str, "start_line": int}', "Read up to 200 lines of a Product repo file.", self.read_repo_file),
            ToolSpec("search_docs", '{"query": str}', "Keyword search over product docs.", self.search_docs),
            ToolSpec("read_doc", '{"path": "<folder>:<relative path>", "start_line": int}', "Read a doc file.", self.read_doc),
            ToolSpec("search_tickets", '{"query": str}', "Search ticket history (existing work items, incl. closed).", self.search_tickets),
            ToolSpec("read_ticket", '{"id": str}',
                     "Read one existing ticket in full (description, criteria, state, parent, links). Use it for a feature that is "
                     "ticketed but not built yet, so you can build on it.", self.read_ticket),
            ToolSpec("list_reference_apps", "{}", "List apps you may read as reference.", self.list_reference_apps),
            ToolSpec(
                "search_reference", '{"app": str, "query": str}', "Search an ALLOWED app's read-only clone (behaviour only).", self.search_reference
            ),
            ToolSpec(
                "read_reference_file", '{"app": str, "path": str, "start_line": int}',
                "Read a file from an ALLOWED app's clone (behaviour only).", self.read_reference_file,
            ),
        ]
        return {t.name: t for t in specs}

    def unavailable(self) -> dict[str, str]:
        """Tools that cannot work in this setup (nothing configured) -> why. analyst-agent is told up front, so she does not
        spend steps (and red lines in the live view) finding out one failed call at a time."""
        off: dict[str, str] = {}
        if self.repo is None:
            off.update({n: "the Product repo is not configured" for n in ("list_repo_dir", "search_repo", "read_repo_file")})
        if not self.docs:
            off.update({n: "no docs folder is configured" for n in ("search_docs", "read_doc")})
        if not self.workitems:
            off.update({n: "Azure Boards is not reachable" for n in ("search_tickets", "read_ticket")})
        if not self.s.ana_allowed_app_list or not self.s.ana_reference_clones_dir:
            off.update({n: "no reference apps are configured" for n in ("list_reference_apps", "search_reference", "read_reference_file")})
        return {n: why for n, why in off.items() if n in self.specs}

    def describe(self) -> str:
        off = self.unavailable()
        return "\n".join(f"- {t.name} {t.args}: {t.description}" for t in self.specs.values() if t.name not in off)

    def call(self, name: str, args: dict) -> str:
        spec = self.specs.get(name)
        if not spec:
            return f"ERROR: unknown tool '{name}'. Available: {', '.join(self.specs)}"
        args = dict(args or {})
        ignored: list[str] = []
        params = inspect.signature(spec.fn).parameters
        if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            ignored = [k for k in args if k not in params]  # a made-up argument must not cost a whole step
            args = {k: v for k, v in args.items() if k in params}
        try:
            out = spec.fn(**args)
        except ToolError as e:
            return f"ERROR: {e}"
        except TypeError as e:
            return f"ERROR: bad arguments for {name}: {e}"
        except Exception as e:  # a failing tool must not kill the loop
            log.warning("Tool %s failed: %s", name, e)
            return f"ERROR: {name} failed: {e}"
        cap = self.s.ana_tool_result_chars
        out = out if len(out) <= cap else out[:cap] + f"\n…[truncated at {cap} chars]"
        if ignored:
            out += f"\n(Ignored unknown argument{'s' if len(ignored) > 1 else ''}: {', '.join(ignored)}. {name} accepts: {', '.join(params)}.)"
        return out
