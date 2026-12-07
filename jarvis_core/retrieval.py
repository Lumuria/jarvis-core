"""Local retrieval over memories and uploaded documents.

HONEST SCOPE: this is a *lexical + hashed-n-gram hybrid* (SQLite FTS5 BM25 fused with cosine similarity of hashed word/bigram/
character-trigram vectors, via reciprocal-rank fusion). It handles Arabic normalisation (diacritics, alef/yaa/taa-marbuta
variants), word-form variants and typos. It is NOT a neural embedding model: it does not understand synonyms or paraphrases with no
shared words, and it does not match Arabic against English. A neural embedding provider can be plugged in later (needs a model or an API key).
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
import zlib
from io import BytesIO

from .redact import SECRET_RE

DIM = 16384
MAX_BYTES = 10 * 1024 * 1024
MAX_CHUNKS = 5000
CHUNK_CHARS, OVERLAP = 900, 150
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".py", ".js", ".ts", ".html", ".htm", ".xml", ".yaml", ".yml", ".ini", ".cfg", ".sql", ".rtf"}
_DIAC = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_STOP = set("the a an of to in and or is are was were be for on at by with as it this that from i you he she we they me my your".split()) | \
    set("في من على الى إلى عن مع هو هي هم انا أنا انت أنت هذا هذه ذلك التي الذي و يا ما لا".split())


class DocError(ValueError):
    pass


def normalize(t: str) -> str:
    t = _DIAC.sub("", t or "").lower()
    t = re.sub("[إأآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return t


def words(t: str) -> list[str]:
    return [w for w in re.findall(r"\w+", normalize(t), flags=re.U) if w not in _STOP]


def vectorize(text: str) -> dict[int, float]:
    ws = words(text)
    feats: dict[int, float] = {}

    def bump(f: str, w: float):
        i = zlib.crc32(f.encode("utf-8")) % DIM
        feats[i] = feats.get(i, 0.0) + w

    for i, w in enumerate(ws):
        bump("w:" + w, 1.0)
        if i + 1 < len(ws):
            bump("b:" + w + " " + ws[i + 1], 0.7)
        if len(w) >= 4:
            p = f"#{w}#"
            for j in range(len(p) - 2):
                bump("c:" + p[j:j + 3], 0.25)
    n = math.sqrt(sum((1 + math.log(v)) ** 2 for v in feats.values())) or 1.0
    return {i: (1 + math.log(v)) / n for i, v in feats.items()}


def cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(i, 0.0) for i, v in a.items())


def _fts_query(q: str) -> str | None:
    toks = list(dict.fromkeys(words(q)))[:24]
    return " OR ".join('"%s"' % t.replace('"', "") for t in toks) if toks else None


def rrf(rankings: list[list], k: int = 60) -> dict:
    out: dict = {}
    for r in rankings:
        for pos, key in enumerate(r):
            out[key] = out.get(key, 0.0) + 1.0 / (k + pos + 1)
    return out


def chunk_text(text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out, cur = [], ""
    for p in paras:
        while len(p) > CHUNK_CHARS:                      # hard-split very long paragraphs at a space
            cut = p.rfind(" ", 0, CHUNK_CHARS)
            cut = cut if cut > CHUNK_CHARS // 2 else CHUNK_CHARS
            if cur:
                out.append(cur); cur = ""
            out.append(p[:cut]); p = p[max(cut - OVERLAP, 1):]
        if len(cur) + len(p) + 2 > CHUNK_CHARS and cur:
            out.append(cur); cur = p
        else:
            cur = (cur + "\n\n" + p) if cur else p
    if cur:
        out.append(cur)
    return out


def extract_text(name: str, data: bytes) -> tuple[str, str]:
    """Return (text, kind). Raises DocError with a human reason; never guesses."""
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise DocError("PDF support needs the 'pypdf' package, which is not installed")
        try:
            pages = [(p.extract_text() or "") for p in PdfReader(BytesIO(data)).pages]
        except Exception as e:
            raise DocError(f"could not read this PDF ({type(e).__name__})")
        text = "\n\n".join(pages).strip()
        if not text:
            raise DocError("this PDF has no text layer (scanned images); OCR is not implemented")
        return text, "pdf"
    if ext == ".docx":
        try:
            import docx
        except ImportError:
            raise DocError("Word support needs the 'python-docx' package, which is not installed")
        try:
            d = docx.Document(BytesIO(data))
            parts = [p.text for p in d.paragraphs] + [" | ".join(c.text for c in r.cells) for t in d.tables for r in t.rows]
        except Exception as e:
            raise DocError(f"could not read this Word file ({type(e).__name__})")
        return "\n\n".join(x for x in parts if x.strip()), "docx"
    if ext in TEXT_EXT or not ext:
        if b"\x00" in data[:4096]:
            raise DocError("this looks like a binary file, not text")
        for enc in ("utf-8-sig", "cp1256", "latin-1"):
            try:
                return data.decode(enc), "text"
            except UnicodeDecodeError:
                continue
    raise DocError(f"file type '{ext or 'unknown'}' is not supported (supported: text/markdown/csv/json/log/code, .pdf with a text layer, .docx)")


class DocumentStore:
    def __init__(self, db, audit=None):
        self.db, self.audit = db, audit

    # ------------------------------------------------------------------ ingest
    def add(self, name: str, data: bytes, project: str | None = None, actor: str = "user") -> dict:
        name = re.sub(r"[\\/]+", "/", name or "").split("/")[-1].strip()[:200]
        if not name:
            raise DocError("a file name is required")
        if not data:
            raise DocError("the file is empty")
        if len(data) > MAX_BYTES:
            raise DocError(f"file is larger than {MAX_BYTES // 1048576} MB")
        sha = hashlib.sha256(data).hexdigest()
        dup = self.db.one("SELECT id,name FROM documents WHERE sha256=?", (sha,))
        if dup:
            return {"id": dup["id"], "duplicate": True, "name": dup["name"]}
        text, kind = extract_text(name, data)
        redactions = 0
        for p in SECRET_RE:                              # secrets in documents are never stored or indexed
            text, n = p.subn("[REDACTED]", text)
            redactions += n
        chunks = chunk_text(text)
        if not chunks:
            raise DocError("no readable text found in the file")
        if len(chunks) > MAX_CHUNKS:
            raise DocError(f"document is too large to index ({len(chunks)} chunks, limit {MAX_CHUNKS})")
        with self.db.tx():
            cur = self.db.execute("INSERT INTO documents(name,sha256,kind,size,chunks,redactions,project,created) VALUES(?,?,?,?,?,?,?,?)",
                                  (name, sha, kind, len(data), len(chunks), redactions, project, time.time()))
            did = cur.lastrowid
            for i, c in enumerate(chunks):
                cc = self.db.execute("INSERT INTO chunks(doc_id,idx,text,vec) VALUES(?,?,?,?)",
                                     (did, i, c, json.dumps([[k, round(v, 5)] for k, v in vectorize(c).items()])))
                self.db.execute("INSERT INTO chunks_fts(rowid,text) VALUES(?,?)", (cc.lastrowid, normalize(c)))
        if self.audit:
            self.audit.log(actor, "document.add", {"id": did, "name": name, "kind": kind, "chunks": len(chunks), "redactions": redactions})
        return {"id": did, "duplicate": False, "name": name, "kind": kind, "chunks": len(chunks), "redactions": redactions}

    def list(self) -> list[dict]:
        return self.db.query("SELECT id,name,kind,size,chunks,redactions,project,created FROM documents ORDER BY id DESC")

    def delete(self, did: int, actor: str = "user") -> bool:
        if not self.db.one("SELECT 1 FROM documents WHERE id=?", (did,)):
            return False
        with self.db.tx():
            for r in self.db.query("SELECT id FROM chunks WHERE doc_id=?", (did,)):
                self.db.execute("DELETE FROM chunks_fts WHERE rowid=?", (r["id"],))
            self.db.execute("DELETE FROM chunks WHERE doc_id=?", (did,))
            self.db.execute("DELETE FROM documents WHERE id=?", (did,))
        if self.audit:
            self.audit.log(actor, "document.delete", {"id": did})
        return True

    # ------------------------------------------------------------------ search
    def search(self, q: str, k: int = 5, project: str | None = None, doc_id: int | None = None) -> list[dict]:
        k = max(1, min(int(k), 20))
        where, params = "", []
        if project:
            where += " AND d.project=?"; params.append(project)
        if doc_id:
            where += " AND d.id=?"; params.append(doc_id)
        lex: list[int] = []
        fq = _fts_query(q)
        if fq:
            lex = [r["id"] for r in self.db.query(
                "SELECT c.id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid JOIN documents d ON d.id=c.doc_id "
                f"WHERE chunks_fts MATCH ?{where} ORDER BY bm25(chunks_fts) LIMIT 50", [fq] + params)]
        qv = vectorize(q)
        vec: list[tuple[float, int]] = []
        if qv:
            for r in self.db.query(f"SELECT c.id,c.vec FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE 1=1{where}", params):
                s = cosine(qv, {i: w for i, w in json.loads(r["vec"])})
                if s > 0.1:
                    vec.append((s, r["id"]))
        vec.sort(reverse=True)
        vec_ids = [i for _, i in vec[:50]]
        vscore = {i: s for s, i in vec}
        fused = rrf([lex, vec_ids])
        top = sorted(fused, key=fused.get, reverse=True)[:k]
        out = []
        for cid in top:
            r = self.db.one("SELECT c.id,c.idx,c.text,d.id AS doc_id,d.name FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id=?", (cid,))
            if r:
                out.append({"chunk_id": cid, "doc_id": r["doc_id"], "document": r["name"], "chunk": r["idx"], "text": r["text"],
                            "score": round(fused[cid], 4), "matched_by": [m for m, ok in (("keyword", cid in lex), ("similarity", cid in vscore)) if ok],
                            "similarity": round(vscore.get(cid, 0.0), 3)})
        return out


def hybrid_memories(memory, q: str, k: int = 5) -> list[dict]:
    """Memory search = FTS5 keyword ranking fused with hashed-vector similarity (Arabic-normalised)."""
    lex = memory.search(q, limit=50) if _fts_query(q) else []
    rows = memory.db.query("SELECT * FROM memories WHERE archived=0 ORDER BY updated DESC LIMIT 3000")
    qv = vectorize(q)
    sims = sorted(((cosine(qv, vectorize(r["content"])), r) for r in rows), key=lambda x: -x[0]) if qv else []
    vec = [r for s, r in sims[:50] if s > 0.1]
    byid = {r["id"]: r for r in lex} | {r["id"]: r for r in vec}
    fused = rrf([[r["id"] for r in lex], [r["id"] for r in vec]])
    ranked = [byid[i] for i in sorted(fused, key=fused.get, reverse=True)[:k]]
    return sorted(ranked, key=lambda r: not r.get('pinned'))        # pinned memories first (stable)


def b64(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except Exception:
        raise DocError("content must be valid base64")
