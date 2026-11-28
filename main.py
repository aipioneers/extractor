"""
AI Pioneers — Document Extractor
================================

Service-as-a-software. Upload a document + JSON Schema, get back validated
JSON and a Markdown rendering of the same data.

ponytail: single file, no auth, no DB, no queue. Add when first customer
needs more than localhost.
"""
from __future__ import annotations

import json
import os
from io import BytesIO
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pypdf import PdfReader

LLM_ENDPOINT = os.environ.get(
    "AUDIUS_LLM_ENDPOINT",
    "http://192.168.212.81:8000/v1/chat/completions",
)
LLM_MODEL = os.environ.get("AUDIUS_LLM_MODEL", "qwen3.5")
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT_SECONDS", "180"))
MAX_DOC_CHARS = int(os.environ.get("MAX_DOC_CHARS", "60000"))

HERE = Path(__file__).parent
app = FastAPI(title="AI Pioneers — Document Extractor", version="0.1.0")

# ponytail: dev-time CORS, allow-all. Tighten before any public deploy.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── file → text ───────────────────────────────────────────────────────────

def extract_text(filename: str, payload: bytes) -> str:
    """Best-effort document text extraction.

    ponytail: only PDF + plaintext for v1. DOCX/scanned-image/HTML → TODO.
    """
    lower = filename.lower()
    if lower.endswith(".pdf"):
        try:
            reader = PdfReader(BytesIO(payload))
            chunks = [(page.extract_text() or "") for page in reader.pages]
            text = "\n\n".join(c.strip() for c in chunks if c.strip())
            if not text:
                raise HTTPException(
                    422,
                    "PDF contained no extractable text (likely a scanned image). "
                    "OCR support is not implemented yet.",
                )
            return text
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(422, f"Could not read PDF: {e}")

    if lower.endswith((".txt", ".md", ".markdown", ".csv", ".json", ".html", ".htm", ".xml")):
        try:
            return payload.decode("utf-8", errors="replace")
        except Exception as e:
            raise HTTPException(422, f"Could not decode text file: {e}")

    raise HTTPException(
        415,
        f"Unsupported file type: {filename}. Supported: pdf, txt, md, csv, json, html, xml.",
    )


# ── LLM call (vLLM / OpenAI-compatible) ───────────────────────────────────

EXTRACT_SYSTEM_PROMPT = (
    "You extract information from documents into a JSON object that matches the "
    "user-provided JSON Schema EXACTLY. Output ONLY the JSON object, no prose, "
    "no markdown, no commentary. If a field is missing in the document, use null "
    "for nullable fields or omit optional fields. Never invent data."
)

async def call_llm(doc_text: str, schema: dict) -> dict:
    truncated = doc_text[:MAX_DOC_CHARS]
    user_msg = (
        "JSON Schema:\n"
        f"```json\n{json.dumps(schema, ensure_ascii=False, indent=2)}\n```\n\n"
        "Document:\n"
        f"```\n{truncated}\n```\n\n"
        "Return the JSON object only."
    )
    body = {
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0,
        # vLLM-specific: guided JSON generation against the schema
        # ponytail: also include response_format for OpenAI-style backends;
        # vLLM accepts both, OpenAI only response_format.
        "response_format": {"type": "json_object"},
        "extra_body": {"guided_json": schema},
    }
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT) as client:
        r = await client.post(LLM_ENDPOINT, json=body)
        if r.status_code >= 400:
            raise HTTPException(502, f"LLM error {r.status_code}: {r.text[:500]}")
        data = r.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise HTTPException(502, f"Unexpected LLM response: {data}")
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        raise HTTPException(
            502,
            f"LLM returned non-JSON content (parse error: {e}). "
            f"First 500 chars: {content[:500]}",
        )


# ── JSON → Markdown ──────────────────────────────────────────────────────

def json_to_md(value, depth: int = 0) -> str:
    """Recursive Markdown rendering of arbitrary JSON.

    ponytail: works for typical extracted-data shapes (dicts, lists, scalars).
    Edge cases (deeply nested, very long arrays) get the same naive layout.
    """
    if isinstance(value, dict):
        lines = []
        for k, v in value.items():
            label = _humanize(k)
            if isinstance(v, (dict, list)):
                heading = "#" * min(depth + 2, 6)
                lines.append(f"{heading} {label}")
                lines.append(json_to_md(v, depth + 1))
            else:
                lines.append(f"- **{label}**: {_render_scalar(v)}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "_(leer)_"
        if all(not isinstance(x, (dict, list)) for x in value):
            return "\n".join(f"- {_render_scalar(x)}" for x in value)
        out = []
        for idx, item in enumerate(value, 1):
            out.append(f"**{idx}.**")
            out.append(json_to_md(item, depth + 1))
        return "\n".join(out)
    return _render_scalar(value)


def _render_scalar(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "✓" if v else "✗"
    return str(v)


def _humanize(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


# ── HTTP ─────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    return (HERE / "static" / "index.html").read_text(encoding="utf-8")


@app.post("/extract")
async def extract(
    file: UploadFile = File(...),
    schema: str = Form(...),
):
    try:
        schema_dict = json.loads(schema)
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"Invalid JSON Schema: {e}")
    if not isinstance(schema_dict, dict):
        raise HTTPException(400, "JSON Schema must be an object at the top level.")

    payload = await file.read()
    if not payload:
        raise HTTPException(400, "Empty file.")

    text = extract_text(file.filename or "untitled", payload)
    data = await call_llm(text, schema_dict)
    return JSONResponse(
        {
            "json": data,
            "markdown": json_to_md(data),
            "meta": {
                "filename": file.filename,
                "text_chars": len(text),
                "truncated": len(text) > MAX_DOC_CHARS,
                "model": LLM_MODEL,
            },
        }
    )


@app.get("/healthz")
async def healthz():
    return {"ok": True, "model": LLM_MODEL, "endpoint": LLM_ENDPOINT}


# Static asset mount (CSS/JS if added later)
if (HERE / "static").is_dir():
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


# ── self-check ────────────────────────────────────────────────────────────

def _self_check() -> None:
    """One runnable check: JSON→MD shape + extract_text on tiny TXT."""
    sample = {
        "title": "Invoice 2026-001",
        "total": 1234.56,
        "paid": True,
        "vendor": None,
        "lines": [{"sku": "A-1", "qty": 3}, {"sku": "B-2", "qty": 1}],
        "tags": ["urgent", "Q2"],
    }
    md = json_to_md(sample)
    assert "**Title**: Invoice 2026-001" in md
    assert "**Paid**: ✓" in md
    assert "**Vendor**: —" in md
    assert "## Lines" in md
    assert "- urgent" in md
    txt = extract_text("notes.txt", b"hello\nworld")
    assert "hello" in txt and "world" in txt
    print("self-check ok")


if __name__ == "__main__":
    _self_check()
