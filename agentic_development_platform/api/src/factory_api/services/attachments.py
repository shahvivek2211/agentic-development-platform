"""Files attached to a request (images, txt, csv, pdf, docx, xlsx), at most 2 MB each.

  Log a request form / request page  -> add_attachment()      files can be added or removed while the request is in Triage
  Send to analyst-agent (Triage)               -> digest_for_ana()      analyst-agent reads each file ONCE and answers with a short note;
                                                              the notes are saved here and travel with the request
  Approve the plan (Approvals)       -> attach_to_tickets()   the images the Human ticked go on the Azure DevOps tickets analyst-agent
                                                              created (analyst-agent does the upload; Agentic Development Platform has no Azure DevOps access)

Where the bytes live: a folder on this PC (FACTORY_FILES_BACKEND=local) or a Blob container on Azure (azure_blob, managed identity).
Agentic Development Platform and analyst-agent share no code, so the checks in `sniff()` are written here too; analyst-agent checks again before she reads or attaches.
Nothing here is sent to the model: only analyst-agent does that, and only after a Human clicked Send to analyst-agent.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import uuid
import zipfile
from pathlib import Path
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_api.clients.base import AgentError
from factory_api.core.config import Settings
from factory_api.db.models import AttachmentRow, IntakeRow, utcnow
from factory_api.db.session import aware
from factory_api.schemas.views import AttachmentView
from factory_api.services.errors import PlatformError

log = logging.getLogger(__name__)

IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
DOC_MIME = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "txt": "text/plain", "md": "text/plain",
            "csv": "text/plain", "tsv": "text/plain", "log": "text/plain"}
TEXT_EXTS = ("txt", "md", "csv", "tsv", "log")
MAX_UNZIPPED = 50 * 1024 * 1024
SUPPORTED = "an image (png, jpg, gif, webp) or a txt, csv, pdf, docx or xlsx file"


def clean_name(name: str) -> str:
    """A safe file name: no folders, only letters, digits, space and . _ -, at most 80 characters."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"[^\w .\-]", "", base, flags=re.UNICODE).strip(" .")
    return (base or "file")[:80]


def sniff(name: str, data: bytes, max_bytes: int) -> tuple[str, str, str]:
    """(extension, mime, kind) of a file judged by its CONTENT, or PlatformError(422) with the reason in plain words."""
    label = clean_name(name)
    ext = label.rsplit(".", 1)[-1].lower() if "." in label else ""

    def no(msg: str) -> PlatformError:
        return PlatformError(422, msg)

    if not data:
        raise no(f"{label} is empty.")
    if len(data) > max_bytes:
        raise no(f"{label} is larger than {max_bytes // (1024 * 1024)} MB. Attach a smaller or cropped file.")
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", IMAGE_MIME["png"], "image"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", IMAGE_MIME["jpg"], "image"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", IMAGE_MIME["gif"], "image"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", IMAGE_MIME["webp"], "image"
    if data[:5] == b"%PDF-":
        return "pdf", DOC_MIME["pdf"], "document"
    if data[4:8] == b"ftyp" or data[:4] == b"\x1aE\xdf\xa3" or (data[:4] == b"RIFF" and data[8:12] == b"AVI "):
        raise no(f"{label} is a video. Video is not supported yet: describe the steps in the request or attach screenshots.")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise no(f"{label} is an old Office file (.doc or .xls). Save it as .docx or .xlsx and attach that.")
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                names = {i.filename for i in infos}
                if sum(i.file_size for i in infos) > MAX_UNZIPPED:
                    raise no(f"{label} unpacks to a very large size and was refused.")
        except zipfile.BadZipFile as e:
            raise no(f"{label} is damaged and cannot be opened.") from e
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise no(f"{label} contains macros, which are not accepted. Save a copy without macros.")
        if "word/document.xml" in names:
            return "docx", DOC_MIME["docx"], "document"
        if "xl/workbook.xml" in names:
            return "xlsx", DOC_MIME["xlsx"], "document"
        raise no(f"{label} is not a supported file. Attach {SUPPORTED}.")
    utf16 = data[:2] in (b"\xff\xfe", b"\xfe\xff")  # "Unicode" text saved by Windows Notepad has NUL bytes by design
    if ext in TEXT_EXTS and (utf16 or b"\x00" not in data[:4096]):
        return ext, DOC_MIME[ext], "document"
    raise no(f"{label} is not a supported file. Attach {SUPPORTED}.")


# ---------------------------------------------------------------- where the bytes live
class FileStore(Protocol):
    def put(self, key: str, data: bytes, mime: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalFileStore:
    """A folder on this PC (default agentic_development_platform/api/data/attachments). Delete the folder to remove every file."""

    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("bad storage key")
        return p

    def put(self, key, data, mime):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key):
        return self._path(key).read_bytes()

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)


class MemoryFileStore:
    """Demo mode and tests: nothing is written to disk."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def put(self, key, data, mime):
        self.files[key] = data

    def get(self, key):
        return self.files[key]

    def delete(self, key):
        self.files.pop(key, None)


class AzureBlobFileStore:
    """A private Blob container (no public access). Signs in with the app's managed identity (AZURE_CLIENT_ID), which needs the
    role Storage Blob Data Contributor on the storage account (infra/main.bicep grants it and creates the container)."""

    def __init__(self, endpoint: str, container: str):
        from azure.core.exceptions import ResourceExistsError
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        if not endpoint:
            raise RuntimeError("Set FACTORY_AZURE_BLOB_ENDPOINT (https://<storage account>.blob.core.windows.net) for FACTORY_FILES_BACKEND=azure_blob")
        self.container = BlobServiceClient(account_url=endpoint, credential=DefaultAzureCredential()).get_container_client(container)
        try:
            self.container.create_container()
        except ResourceExistsError:
            pass

    def put(self, key, data, mime):
        from azure.storage.blob import ContentSettings

        self.container.upload_blob(key, data, overwrite=True, content_settings=ContentSettings(content_type=mime))

    def get(self, key):
        return self.container.download_blob(key).readall()

    def delete(self, key):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.container.delete_blob(key)
        except ResourceNotFoundError:
            pass


def make_file_store(s: Settings) -> FileStore:
    if s.mode == "demo":
        return MemoryFileStore()
    if s.files_backend == "azure_blob":
        return AzureBlobFileStore(s.azure_blob_endpoint, s.azure_blob_container)
    return LocalFileStore(s.files_dir)


# ---------------------------------------------------------------- the platform part
def view(a: AttachmentRow) -> AttachmentView:
    return AttachmentView(id=a.id, request_id=a.request_id, name=a.name, mime=a.mime, kind=a.kind, size=a.size,  # type: ignore[arg-type]
                          uploaded_by=a.uploaded_by, uploaded_at=(aware(a.created_at) or utcnow()).isoformat(), note=a.note,
                          note_status=a.note_status)  # type: ignore[arg-type]


class AttachmentMixin:
    """Mixed into Platform (services/platform.py). Needs self.settings, self.sessions, self.adapters and self.files."""

    def _att_rows(self, s: Session, request_id: str) -> list[AttachmentRow]:
        return list(s.scalars(select(AttachmentRow).where(AttachmentRow.request_id == request_id).order_by(AttachmentRow.created_at, AttachmentRow.id)))

    def attachments_by_request(self, request_ids: list[str]) -> dict[str, list[AttachmentView]]:
        """One query for many requests: {request id: its files}."""
        out: dict[str, list[AttachmentView]] = {}
        if not request_ids:
            return out
        with self.sessions() as s:
            rows = s.scalars(select(AttachmentRow).where(AttachmentRow.request_id.in_(request_ids)).order_by(AttachmentRow.created_at, AttachmentRow.id))
            for a in rows:
                out.setdefault(a.request_id, []).append(view(a))
        return out

    def attachment_counts(self) -> dict[str, int]:
        with self.sessions() as s:
            return dict(s.execute(select(AttachmentRow.request_id, func.count()).group_by(AttachmentRow.request_id)).all())

    def attachments(self, request_id: str) -> list[AttachmentView]:
        return self.attachments_by_request([request_id]).get(request_id, [])

    def _open_row(self, s: Session, request_id: str) -> IntakeRow:
        row = s.get(IntakeRow, request_id)
        if not row or row.category != "request":
            raise PlatformError(404, f"Request {request_id} not found")
        if row.status != "triage":
            raise PlatformError(409, f"{request_id} was already {row.status}: its files can no longer be changed.")
        return row

    def add_attachment(self, request_id: str, filename: str, data: bytes, by: str) -> AttachmentView:
        cfg: Settings = self.settings
        with self.sessions() as s:
            self._open_row(s, request_id)
            existing = self._att_rows(s, request_id)
            if len(existing) >= cfg.attachment_max_files:
                raise PlatformError(422, f"A request can have at most {cfg.attachment_max_files} files.")
            ext, mime, kind = sniff(filename, data, cfg.attachment_max_bytes)
            sha = hashlib.sha256(data).hexdigest()
            if any(a.sha256 == sha for a in existing):
                raise PlatformError(409, f"{clean_name(filename)} is already attached to this request.")
            name = clean_name(filename)
            if not name.lower().endswith("." + ext) and not (ext == "jpg" and name.lower().endswith(".jpeg")):
                name = f"{name}.{ext}"  # the name shows what the file really is
            att_id = f"ATT-{utcnow():%Y%m%d}-{uuid.uuid4().hex[:6]}"
            key = f"{request_id}/{att_id}"
            self.files.put(key, data, mime)
            row = AttachmentRow(id=att_id, request_id=request_id, name=name[:120], mime=mime, kind=kind, size=len(data), sha256=sha,
                                storage_key=key, uploaded_by=by)
            s.add(row)
            s.commit()
            return view(row)

    def delete_attachment(self, att_id: str, by: str) -> None:
        with self.sessions() as s:
            row = s.get(AttachmentRow, att_id)
            if not row:
                raise PlatformError(404, "File not found")
            self._open_row(s, row.request_id)
            key = row.storage_key
            s.delete(row)
            s.commit()
        try:
            self.files.delete(key)
        except Exception as e:  # noqa: BLE001 - the record is gone; a leftover file is cleaned up by the storage lifecycle rule
            log.warning("Could not delete stored file %s: %s", key, e)

    def attachment_file(self, att_id: str) -> tuple[AttachmentView, bytes]:
        with self.sessions() as s:
            row = s.get(AttachmentRow, att_id)
            if not row:
                raise PlatformError(404, "File not found")
            v = view(row)
            key = row.storage_key
        try:
            return v, self.files.get(key)
        except Exception as e:  # noqa: BLE001
            log.warning("Stored file %s is missing: %s", key, e)
            raise PlatformError(404, "The file is no longer stored.") from e

    # ---- Send to analyst-agent ----
    def digest_for_ana(self, s: Session, request_id: str, ana) -> list[dict]:
        """Have analyst-agent read the files of a request (once) and keep her notes on the rows. Returns the notes to send with the request.
        Raises PlatformError when analyst-agent cannot be reached or refuses: nothing was sent, the person can try again."""
        rows = self._att_rows(s, request_id)
        if not rows:
            return []
        try:
            files = [(a.name, self.files.get(a.storage_key)) for a in rows]
        except Exception as e:  # noqa: BLE001
            raise PlatformError(409, f"A stored file could not be read ({e}). Remove it and attach it again.") from e
        try:
            notes = ana.digest_attachments(files)
        except AgentError as e:
            hint = " Restart analyst-agent after updating her." if e.status in (404, 405) else ""
            raise PlatformError(409 if e.status == 409 else 502, f"analyst-agent could not read the attached files: {e}.{hint} Nothing was sent.") from e
        if len(notes) != len(rows):
            raise PlatformError(502, "analyst-agent answered with a different number of notes than files. Nothing was sent.")
        for a, n in zip(rows, notes, strict=True):
            a.note, a.note_status = str(n.get("note", ""))[:2000], "read" if n.get("status") == "read" else "not_read"
        return [{"name": a.name, "kind": n.get("kind") or a.kind, "status": a.note_status, "note": a.note, "size": a.size}
                for a, n in zip(rows, notes, strict=True)]

    # ---- after the plan was approved ----
    def attach_to_tickets(self, agent_id: str, request_id: str, attachment_ids: list[str], by: str) -> str:
        """analyst-agent puts the chosen images on the tickets she created. Never raises: the plan is already approved, so a failure is
        reported in words (and can be done again by hand in Azure DevOps). Returns what happened, for the decision and the run log."""
        if not attachment_ids:
            return ""
        with self.sessions() as s:
            rows = [a for a in self._att_rows(s, request_id) if a.id in set(attachment_ids) and a.kind == "image"]
        if not rows:
            return "No image to attach."
        try:
            files = [(a.name, self.files.get(a.storage_key)) for a in rows]
            res = self.adapter(agent_id).attach_images(request_id, files, by)
        except (AgentError, PlatformError) as e:
            log.warning("Attaching images to the tickets of %s failed: %s", request_id, e)
            msg = getattr(e, "message", None) or str(e)
            return f"The tickets were created, but the images could not be attached: {msg}. Attach them by hand in Azure DevOps."
        except Exception as e:  # noqa: BLE001
            log.warning("Attaching images to the tickets of %s failed: %s", request_id, e)
            return "The tickets were created, but the images could not be attached. Attach them by hand in Azure DevOps."
        done = res.get("attached", [])
        tickets = sorted({f"#{a['ticket']}" for a in done}, key=lambda t: int(t[1:]) if t[1:].isdigit() else 0)
        parts = []
        if done:
            names = sorted({a["name"] for a in done})
            parts.append(f"{len(names)} image{'s' if len(names) != 1 else ''} attached to {', '.join(tickets)}")
        if res.get("skipped"):
            parts.append(f"{len(res['skipped'])} already there")
        if res.get("failed"):
            parts.append("not attached: " + "; ".join(f"{f['name']} ({f.get('why', 'failed')})" for f in res["failed"][:3]))
        return ". ".join(parts) or "Nothing was attached."
