import io
import struct
import zipfile
import zlib

from factory_api.services.attachments import MemoryFileStore, clean_name, sniff
from factory_api.services.errors import PlatformError


def png() -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(
        b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")


def office(member: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(member, "<x/>")
    return buf.getvalue()


def new_request(client) -> str:
    r = client.post("/api/requests", json={"kind": "verbal", "title": "Bulk edit tags", "text": "See the screenshot"})
    assert r.status_code == 201
    return r.json()["id"]


def up(client, rid, name, data, **kw):
    return client.post(f"/api/requests/{rid}/attachments", files={"file": (name, data, "application/octet-stream")}, **kw)


def test_sniff_judges_by_content_not_name():
    assert sniff("a.txt", png(), 2**21)[::2] == ("png", "image")
    assert sniff("x.docx", office("word/document.xml"), 2**21)[0] == "docx"
    assert sniff("x.xlsx", office("xl/workbook.xml"), 2**21)[0] == "xlsx"
    assert sniff("n.csv", b"a,b\n1,2\n", 2**21)[0] == "csv"
    assert sniff("n.txt", "hi".encode("utf-16"), 2**21)[0] == "txt"
    assert clean_name("..\\..\\evil/na me?.png") == "na me.png"


def test_sniff_refusals():
    for name, data, why in [("e.txt", b"", "empty"), ("big.png", png() + b"0" * 2**21, "larger than 2 MB"),
                            ("v.mp4", b"\x00\x00\x00\x18ftypmp42", "Video is not supported yet"),
                            ("o.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 9, "old Office"),
                            ("m.docx", office("word/vbaProject.bin"), "macros"), ("b.docx", b"PK\x03\x04junk", "damaged"),
                            ("x.exe", b"MZ\x90\x00", "not a supported"), ("n.txt", b"a\x00b", "not a supported")]:
        try:
            sniff(name, data, 2**21)
        except PlatformError as e:
            assert e.status == 422 and why in e.message, (name, e.message)
        else:
            raise AssertionError(name)


def test_upload_list_download_delete(client):
    rid = new_request(client)
    r = up(client, rid, "shot.png", png())
    assert r.status_code == 201
    a = r.json()
    assert a["kind"] == "image" and a["mime"] == "image/png" and a["uploaded_by"] == "Alex" and a["note_status"] == ""
    assert up(client, rid, "again.png", png()).status_code == 409  # same bytes
    assert up(client, rid, "notes", b"line one\n").status_code == 422  # plain text needs a .txt/.csv/... name
    assert up(client, rid, "pic.txt", png() + b"1").json()["name"] == "pic.txt.png"  # the name shows what the file really is
    assert client.delete(f"/api/attachments/{client.get(f'/api/requests/{rid}/attachments').json()[1]['id']}").status_code == 204
    assert up(client, rid, "notes.txt", b"line one\n").status_code == 201
    assert [x["name"] for x in client.get(f"/api/requests/{rid}/attachments").json()] == ["shot.png", "notes.txt"]
    f = client.get(f"/api/attachments/{a['id']}/file")
    assert f.content == png() and f.headers["content-type"] == "image/png" and f.headers["content-disposition"].startswith("inline")
    assert f.headers["x-content-type-options"] == "nosniff" and "sandbox" in f.headers["content-security-policy"]
    t = client.get(f"/api/attachments/{client.get(f'/api/requests/{rid}/attachments').json()[1]['id']}/file")
    assert t.headers["content-disposition"].startswith("attachment")
    items = client.get("/api/triage", params={"category": "request"}).json()
    assert next(i for i in items if i["id"] == rid)["attachments"] == 2
    assert client.get(f"/api/requests/{rid}").json()["attachments"][0]["name"] == "shot.png"
    assert client.delete(f"/api/attachments/{a['id']}").status_code == 204
    assert client.delete(f"/api/attachments/{a['id']}").status_code == 404
    assert client.get(f"/api/attachments/{a['id']}/file").status_code == 404


def test_upload_limits_and_unknown_request(client):
    rid = new_request(client)
    assert up(client, rid, "big.png", png() + b"0" * (2 * 1024 * 1024)).status_code == 422
    assert up(client, rid, "v.mp4", b"\x00\x00\x00\x18ftypmp42").status_code == 422
    assert up(client, "REQ-NOPE", "a.txt", b"x").status_code == 404
    for i in range(6):
        assert up(client, rid, f"n{i}.txt", f"note {i}".encode()).status_code == 201
    assert up(client, rid, "n7.txt", b"seventh").status_code == 422  # at most 6 files


def test_send_to_ana_reads_files_once_and_locks_them(client):
    rid = new_request(client)
    up(client, rid, "shot.png", png())
    up(client, rid, "spec.txt", b"Tags must be editable in bulk")
    r = client.post(f"/api/triage/{rid}", json={"action": "send", "type": "feature"})
    assert r.status_code == 200 and r.json()["attachments"] == 2
    files = client.get(f"/api/requests/{rid}/attachments").json()
    assert all(x["note_status"] == "read" and x["note"].startswith("Demo note for") for x in files)
    assert any("2 attached files read" in e["event"] for e in client.get("/api/log", params={"agent": "analyst"}).json())
    assert up(client, rid, "late.txt", b"too late").status_code == 409  # analyst-agent owns the request now
    assert client.delete(f"/api/attachments/{files[0]['id']}").status_code == 409


def test_dita_does_not_take_files_yet(client):
    rid = new_request(client)
    up(client, rid, "q.txt", b"which orders are stuck")
    r = client.post(f"/api/triage/{rid}", json={"action": "send", "target": "data", "database": "orders"})
    assert r.status_code == 422


def test_attach_to_tickets_after_approval(client):
    p = client.app.state.platform
    assert isinstance(p.files, MemoryFileStore)  # demo mode never writes files to disk
    assert p.attach_to_tickets("analyst", "REQ-0412", [], "Alex") == ""
    assert p.attach_to_tickets("analyst", "REQ-0412", ["ATT-none"], "Alex") == "No image to attach."
