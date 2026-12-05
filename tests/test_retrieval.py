"""Slice 8 - memory + document retrieval. Real files (real .docx via python-docx, real minimal PDF) are ingested; no mocks.
Scope is lexical+hashed-n-gram hybrid, NOT neural embeddings - the tests below pin that honest scope (see test_known_limits)."""
import base64
import io

import pytest
from fastapi.testclient import TestClient

from jarvis_core.api import create_app
from jarvis_core import retrieval as R


def mk(settings):
    app = create_app(settings, [])
    return app, TestClient(app, headers={"Authorization": "Bearer " + settings.token})


def up(c, name, data, **kw):
    return c.post("/api/documents", json={"name": name, "content_base64": base64.b64encode(data).decode(), **kw})


def pdf_bytes(text):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"]
    stream = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET"
    objs += [f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()


def test_arabic_normalisation_and_hashing():
    assert R.normalize("أَحْمَد") == R.normalize("احمد")
    assert R.normalize("مدرسة") == R.normalize("مدرسه") and R.normalize("إنترنت") == R.normalize("انترنت")
    assert R.cosine(R.vectorize("invoice payment overdue"), R.vectorize("overdue invoice payments")) > 0.6
    assert R.cosine(R.vectorize("invoice payment"), R.vectorize("football world cup")) < 0.05


def test_text_document_search_finds_the_right_chunk(settings):
    app, c = mk(settings)
    body = ("Chapter one covers gardening and tomatoes.\n\n" + "filler words here. " * 80 + "\n\n"
            "The router password rotation policy requires changing credentials every ninety days.\n\n" + "other filler. " * 80)
    r = up(c, "notes.txt", body.encode())
    assert r.status_code == 200 and r.json()["chunks"] >= 2
    hits = c.get("/api/search", params={"q": "router credential rotation", "scope": "documents"}).json()["documents"]
    assert hits and "rotation policy" in hits[0]["text"] and hits[0]["document"] == "notes.txt"
    assert "keyword" in hits[0]["matched_by"]


def test_real_docx_and_pdf_are_extracted(settings):
    docx = pytest.importorskip("docx")
    pytest.importorskip("pypdf")
    app, c = mk(settings)
    d = docx.Document(); d.add_paragraph("The warranty for the Synology NAS lasts three years."); t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Supplier", "Acme Storage"
    buf = io.BytesIO(); d.save(buf)
    assert up(c, "nas.docx", buf.getvalue()).json()["kind"] == "docx"
    assert up(c, "invoice.pdf", pdf_bytes("Invoice 4471 is payable by March")).json()["kind"] == "pdf"
    h1 = c.get("/api/search", params={"q": "synology warranty", "scope": "documents"}).json()["documents"]
    h2 = c.get("/api/search", params={"q": "invoice payable", "scope": "documents"}).json()["documents"]
    h3 = c.get("/api/search", params={"q": "supplier acme", "scope": "documents"}).json()["documents"]
    assert h1[0]["document"] == "nas.docx" and h2[0]["document"] == "invoice.pdf" and h3[0]["document"] == "nas.docx"


def test_arabic_document_with_diacritics_and_variants(settings):
    app, c = mk(settings)
    up(c, "ar.txt", "اجتماع مجلس الإدارة سيُعقد يوم الأحد في المدرسةِ الرئيسية.\n\nقائمة المشتريات: خبز وحليب.".encode("utf-8"))
    h = c.get("/api/search", params={"q": "اجتماع المدرسه", "scope": "documents"}).json()["documents"]
    assert h and "مجلس" in h[0]["text"]


def test_secrets_in_documents_are_redacted_never_stored(settings):
    app, c = mk(settings)
    key = "sk-" + "a1b2c3d4" * 5
    r = up(c, "cfg.txt", f"server config\nopenai key is {key}\nhost = nas.local\n".encode())
    assert r.json()["redactions"] >= 1
    blob = " ".join(x["text"] for x in app.db.query("SELECT text FROM chunks")) + str(app.db.query("SELECT * FROM chunks_fts"))
    assert key not in blob
    assert key not in str(c.get("/api/search", params={"q": "openai key"}).json())


def test_validation_limits_and_duplicates(settings):
    app, c = mk(settings)
    assert up(c, "e.txt", b"").status_code == 422
    assert up(c, "x.exe", b"MZ\x00\x00binary").status_code == 422
    assert up(c, "scan.pdf", b"%PDF-1.4 not really").status_code == 422
    assert c.post("/api/documents", json={"name": "a.txt", "content_base64": "###notbase64"}).status_code == 422
    assert up(c, "../../evil.txt", b"hello world document").json()["name"] == "evil.txt"    # path stripped
    a = up(c, "same.txt", b"duplicate content here").json(); b = up(c, "other-name.txt", b"duplicate content here").json()
    assert b["duplicate"] is True and b["id"] == a["id"]
    big = b"x " * (R.MAX_BYTES // 2 + 10)
    assert up(c, "big.txt", big).status_code == 422
    anon = TestClient(app)
    assert anon.get("/api/documents").status_code in (401, 403) and anon.post("/api/documents", json={"name": "a", "content_base64": ""}).status_code in (401, 403)


def test_delete_removes_document_chunks_and_index(settings):
    app, c = mk(settings)
    did = up(c, "gone.txt", b"unique zebra crossing sentence for deletion").json()["id"]
    assert c.get("/api/search", params={"q": "zebra", "scope": "documents"}).json()["documents"]
    assert c.delete(f"/api/documents/{did}").status_code == 200
    assert c.get("/api/search", params={"q": "zebra", "scope": "documents"}).json()["documents"] == []
    assert app.db.query("SELECT count(*) n FROM chunks")[0]["n"] == 0 and app.db.query("SELECT count(*) n FROM chunks_fts")[0]["n"] == 0
    assert c.delete(f"/api/documents/{did}").status_code == 404


def test_memory_hybrid_finds_word_form_variants_keyword_misses(settings):
    app, c = mk(settings)
    c.post("/api/memory", json={"content": "Customer prefers invoices by email on Sundays", "category": "general"})
    c.post("/api/memory", json={"content": "Printer toner is in the storage cupboard", "category": "general"})
    assert app.memory.search("invoicing emailed") == []                           # plain keyword search misses
    hits = app.memory.hybrid("invoicing emailed", 3)
    assert hits and "invoices" in hits[0]["content"]


def test_chat_commands_and_local_assistant_use_documents(settings):
    app, c = mk(settings)
    up(c, "policy.txt", b"Backups must be copied to the NAS every night at 02:00 by the admin.")
    assert "NAS" in c.post("/api/chat", json={"message": "/docs nightly backup copied"}).json()["reply"]
    r = c.post("/api/chat", json={"message": "search my documents for NAS backups"}).json()
    assert "policy.txt" in r["reply"] and r["handled_by"] == "local"
    assert "nothing" in c.post("/api/chat", json={"message": "search my documents for quantum chromodynamics"}).json()["reply"].lower()


def test_documents_survive_backup_and_restore(settings):
    app, c = mk(settings)
    up(c, "keep.txt", b"remember the purple elephant protocol")
    name = c.post("/api/backups").json()["name"]
    for d in c.get("/api/documents").json():
        c.delete(f"/api/documents/{d['id']}")
    assert c.post(f"/api/backups/{name}/restore", json={"confirm": f"RESTORE {name}"}).status_code == 200
    assert c.get("/api/search", params={"q": "purple elephant", "scope": "documents"}).json()["documents"]


def test_known_limits_no_synonym_or_cross_language_matching(settings):
    """Pins the honest scope: this is NOT neural semantic search."""
    app, c = mk(settings)
    up(c, "car.txt", b"The automobile requires an oil change every six months.")
    assert c.get("/api/search", params={"q": "vehicle lubricant service", "scope": "documents"}).json()["documents"] == []
    assert c.get("/api/search", params={"q": "سيارة زيت", "scope": "documents"}).json()["documents"] == []
