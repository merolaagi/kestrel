"""Knowledge bases: text extraction, chunking and BM25 search (no embedding provider needed)."""
from __future__ import annotations

import html
import io
import math
import re
import zipfile
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from ..models import KBChunk, KBDoc

WORD = re.compile(r"[a-z0-9][a-z0-9'_-]*")
STOP = set("a an and are as at be but by for from has have i if in into is it its of on or our so that the their "
           "then there these this to was we were what when which who will with you your".split())
MAX_DOC_BYTES = 25 * 1024 * 1024


def tokens(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if len(data) > MAX_DOC_BYTES:
        raise ValueError("File is larger than 25 MB")
    if name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise ValueError("PDF support needs the pypdf package") from e
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((p.extract_text() or "") for p in reader.pages)
    if name.endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        return html.unescape(re.sub(r"<[^>]+>", "", xml))
    text = data.decode("utf-8", errors="replace")
    if name.endswith((".html", ".htm")):
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    if name.endswith((".txt", ".md", ".csv", ".json", ".html", ".htm", ".log", ".yaml", ".yml", ".tsv", ".xml", ".rst")) \
            or "." not in name:
        return text
    raise ValueError("Supported files: PDF, Word (.docx), text, Markdown, CSV, JSON, HTML")


def chunk(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out, cur = [], ""
    for p in paras:
        while len(p) > size:
            head, p = p[:size], p[size - overlap:]
            if cur:
                out.append(cur)
                cur = ""
            out.append(head)
        if len(cur) + len(p) + 2 <= size:
            cur = (cur + "\n\n" + p).strip()
        else:
            if cur:
                out.append(cur)
            cur = (cur[-overlap:] + "\n\n" + p).strip() if cur else p
    if cur:
        out.append(cur)
    return out


def add_document(db: DB, kb_id: int, filename: str, data: bytes, person_id: int | None) -> KBDoc:
    text = extract_text(filename, data)
    if not text.strip():
        raise ValueError("No text found in that file (scanned PDFs need OCR first)")
    parts = chunk(text)
    doc = KBDoc(kb_id=kb_id, filename=filename[:255], chars=len(text), chunks=len(parts), added_by=person_id)
    db.add(doc)
    db.flush()
    db.add_all(KBChunk(kb_id=kb_id, doc_id=doc.id, ord=i, text=t) for i, t in enumerate(parts))
    return doc


def search(db: DB, kb_ids: list[int], query: str, k: int = 5) -> list[dict]:
    """Okapi BM25 over the chunks of the given knowledge bases."""
    if not kb_ids:
        return []
    rows = db.execute(select(KBChunk.id, KBChunk.text, KBChunk.doc_id, KBDoc.filename)
                      .join(KBDoc, KBDoc.id == KBChunk.doc_id).where(KBChunk.kb_id.in_(kb_ids))).all()
    if not rows:
        return []
    q = tokens(query)
    if not q:
        return []
    docs = [Counter(tokens(r[1])) for r in rows]
    n = len(docs)
    avg = sum(sum(d.values()) for d in docs) / n or 1
    df = Counter(t for d in docs for t in set(d) if t in q)
    k1, b = 1.5, 0.75
    scored = []
    for r, d in zip(rows, docs):
        dl = sum(d.values()) or 1
        s = 0.0
        for t in q:
            if t in d:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * d[t] * (k1 + 1) / (d[t] + k1 * (1 - b + b * dl / avg))
        if s > 0:
            scored.append((s, r))
    scored.sort(key=lambda x: -x[0])
    return [{"score": round(s, 3), "text": r[1], "source": r[3], "chunk_id": r[0]} for s, r in scored[:k]]
