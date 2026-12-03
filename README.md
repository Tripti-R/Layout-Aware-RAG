# Layout-Aware-RAG

Layout-aware document understanding for RAG. A PDF is parsed with layout awareness (columns, sections, tables, figures),
converted into **one unified text document** (tables as markdown, figures described by a vision model), chunked by
heading, and embedded with Ollama. This phase ends at the vector index and a search demo; answer generation is a later phase.

```mermaid
flowchart TD
    A[Upload PDF - FastAPI] --> B[Extract - PyMuPDF / Docling / MinerU]
    B --> C[Layout analysis - columns, sections, tables, figures]
    B -. scanned pages .-> O[OCR fallback - Tesseract via PyMuPDF]
    O --> C
    C --> D[Enrich figures - crop + Ollama vision model]
    D --> E[Compose unified document - unified.md + blocks.json]
    E --> F[Chunk - heading aware, tables and figures standalone]
    F --> G[Embed - Ollama embedding model]
    G --> H[(Vector index - vectors.npy + chunks.json)]
    H --> I[Search API and UI - top-k with page and bbox]
```

## Setup

```bash
cd multimodal-document-intelligence
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt                           # core pipeline
pip install -r requirements-extractors.txt                # optional: Docling, Marker, MinerU, ...
cp .env.example .env

ollama pull nomic-embed-text
ollama pull qwen3-vl:8b-instruct                          # or a smaller / different vision model
```

OCR for scanned pages uses PyMuPDF's Tesseract hook, so install Tesseract (with the `eng` language data) if you need it.

## Run

```bash
uvicorn app.api.server:app --reload --port 8000           # backend
cd web-ui && npm install && npm run dev                   # UI at http://localhost:5173
```

In the UI run **PyMuPDF (full pipeline)** on a PDF, then use the *Search* panel. Outputs per document:

| Path | Content |
|---|---|
| `data/processed/pymupdf/<id>_native_layout.json` | layout elements with page, bbox, section, reading order |
| `data/unified/<id>/unified.md` | the unified text document |
| `data/unified/<id>/blocks.json` | same content as ordered blocks with provenance |
| `data/unified/<id>/figures/` | figure crops and cached vision-model answers |
| `data/vectors/<id>/` | `vectors.npy`, `chunks.json`, `meta.json` |

Search from the API: `GET /api/search?document_id=<id>&q=<question>&k=5&chunk_type=table`.

## Tests and evaluation

```bash
pytest                                                    # no Ollama needed (embeddings and VLM are faked)
python scripts/eval_retrieval.py --document-id <id> --questions eval/questions.json --k 3
```

`eval/questions.example.json` shows the question format. To measure what the vision model adds, ingest the same PDF
under two file names (one with `ENABLE_VLM=false`) and compare the figure rows of the two reports.

Note: the tests validate the pipeline mechanics with a synthetic PDF and a bag-of-words fake embedder. Real retrieval
quality depends on the Ollama models and must be measured on your own documents with the evaluation script.
