# AI Pioneers — Document Extractor

Service-as-a-software. Upload a document + JSON Schema → get validated JSON
and a Markdown rendering. Runs against a vLLM endpoint on EU infrastructure.

```
[ User uploads PDF/TXT ] + [ JSON Schema ]
                 │
                 ▼
   ┌────────────────────────────┐
   │  FastAPI /extract          │
   │   1. parse file → text     │
   │   2. POST to vLLM with     │
   │      guided_json + schema  │
   │   3. validate + render MD  │
   └────────────────────────────┘
                 │
                 ▼
       { "json": {...}, "markdown": "..." }
```

## Run locally

```bash
cd extractor
python -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env  # edit if your vLLM is elsewhere
uvicorn main:app --reload --port 8765
```

Then open <http://localhost:8765>.

## Self-check

```bash
python main.py        # runs the embedded asserts; prints "self-check ok"
```

## Supported inputs

- PDF (text-based; OCR for scanned PDFs is TODO)
- TXT, MD, CSV, JSON, HTML, XML

`docx`, images, and scanned PDFs are out for v1. Add when first paying use case
demands.

## API

### `POST /extract`

`multipart/form-data`:

| field   | type   | required | notes                                  |
|---------|--------|----------|----------------------------------------|
| `file`  | binary | yes      | the document                           |
| `schema`| string | yes      | JSON Schema (top-level object)         |

Response:

```json
{
  "json":    { ... matches your schema ... },
  "markdown":"## Title\n- **Field**: value\n...",
  "meta":    {"filename": "...", "text_chars": 4321, "truncated": false, "model": "qwen3.5"}
}
```

### `GET /healthz`

`{ "ok": true, "model": "...", "endpoint": "..." }`

## ponytail notes

- One file backend (`main.py`), one HTML frontend. No DB, no auth, no queue.
- vLLM `guided_json` for structured output; `response_format: json_object`
  as fallback for OpenAI-style backends.
- JSON→MD is a 20-line naive renderer. Works for typical extracted shapes.
  Replace when someone needs tables/footnotes/code blocks rendered.
- No multi-tenancy. Add when first customer arrives. Sample queue layer:
  Postgres + Celery, or roll into `pioneers-cloud` API.

## Constitution flag

Currently points at `audius`-internal vLLM (Clause 3 — Zero audius IP). For
public AI Pioneers launch this must move to a non-audius EU endpoint (e.g.
own vLLM on Hetzner / IONOS / StackIT).
