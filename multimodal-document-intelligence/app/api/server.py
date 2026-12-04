from __future__ import annotations

from pathlib import Path
import logging
from typing import Any
import uuid

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import resolve_path, settings
from app.extractors.runner import (
    OutputFile,
    SUPPORTED_TOOLS,
    ToolNotInstalledError,
    UnsupportedToolError,
    run_extractor,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORIGINALS_DIR = resolve_path(settings.originals_dir)
PROCESSED_DIR = resolve_path(settings.processed_dir)


logging.basicConfig(level=logging.INFO, format='[%(asctime)s] %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('mdi.api')


app = FastAPI(title=settings.project_name)

# React dev servers default to 5173 (Vite) and 3000 (CRA)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"] ,
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request, call_next):
    logger.info('HTTP %s %s', request.method, request.url.path)
    response = await call_next(request)
    logger.info('HTTP %s %s -> %s', request.method, request.url.path, response.status_code)
    return response


def _ensure_dirs() -> None:
    ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


def _save_upload(file: UploadFile) -> Path:
    _ensure_dirs()

    filename = file.filename or "upload.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF uploads are supported")

    upload_id = uuid.uuid4().hex
    out_path = ORIGINALS_DIR / f"{upload_id}_{Path(filename).name}"
    logger.info('UPLOAD saving to %s', out_path)

    # Stream to disk
    bytes_written = 0
    with out_path.open("wb") as f:
        while True:
            chunk = file.file.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            bytes_written += len(chunk)
            if bytes_written > settings.max_upload_mb * 1024 * 1024:
                f.close()
                out_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds {settings.max_upload_mb} MB limit",
                )

    logger.info('UPLOAD saved %s (%s bytes)', out_path, bytes_written)
    return out_path


def _resolve_processed_relative_path(rel_path: str) -> Path:
    # Lock reads to data/processed only.
    resolved = (PROJECT_ROOT / rel_path).resolve()
    processed_root = PROCESSED_DIR.resolve()

    try:
        resolved.relative_to(processed_root)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid path") from exc

    return resolved


@app.get("/api/tools")
def list_tools() -> dict[str, Any]:
    return {
        "tools": [
            {"id": tool_id, "label": label}
            for tool_id, label in SUPPORTED_TOOLS.items()
        ]
    }


@app.post("/api/process/{tool_id}")
def process_pdf(tool_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        logger.info('PROCESS tool=%s filename=%s', tool_id, file.filename)
        saved_path = _save_upload(file)

        logger.info('PROCESS starting extractor tool=%s pdf=%s', tool_id, saved_path)
        document_id, outputs = run_extractor(tool_id, saved_path)
        logger.info('PROCESS finished tool=%s document_id=%s outputs=%s', tool_id, document_id, [o.absolute_path for o in outputs])
        return {
            "ok": True,
            "tool": tool_id,
            "tool_label": SUPPORTED_TOOLS.get(tool_id, tool_id),
            "document_id": document_id,
            "uploaded_pdf": str(saved_path),
            "outputs": [o.to_dict() for o in outputs],
        }

    except HTTPException:
        raise  # keep 400/413 from _save_upload instead of turning them into 500

    except UnsupportedToolError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    except ToolNotInstalledError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    except Exception as exc:
        logger.exception('PROCESS unexpected error')
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.get("/api/result")
def get_result(relative_path: str) -> dict[str, Any]:
    logger.info('RESULT get %s', relative_path)
    path = _resolve_processed_relative_path(relative_path)

    if not path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    if path.suffix.lower() == ".json":
        import json

        return {
            "ok": True,
            "type": "json",
            "relative_path": relative_path,
            "data": json.loads(path.read_text(encoding="utf-8")),
        }

    if path.suffix.lower() in {".md", ".txt"}:
        return {
            "ok": True,
            "type": "text",
            "relative_path": relative_path,
            "data": path.read_text(encoding="utf-8"),
        }

    raise HTTPException(status_code=415, detail="Unsupported file type")


@app.post("/api/reconstruct/{document_id}")
def reconstruct_document_api(document_id: str) -> dict[str, Any]:
    """Reconstruct a canonical JSON from existing source outputs only."""
    from app.reconstruction.pipeline import reconstruct_document

    try:
        return reconstruct_document(document_id, str(PROCESSED_DIR))
    except Exception as exc:
        logger.exception("RECONSTRUCTION unexpected error")
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.post("/api/process-images")
def process_images(layout_relative_path: str, overwrite: bool = True) -> dict[str, Any]:
    """Run standalone vision processing against already-extracted PDF assets."""
    layout_path = _resolve_processed_relative_path(layout_relative_path)

    if not layout_path.exists():
        raise HTTPException(status_code=404, detail="Layout JSON not found")

    if layout_path.suffix.lower() != ".json":
        raise HTTPException(status_code=400, detail="Layout path must be a JSON file")

    from app.vision.extract_images import extract_images

    try:
        payload = extract_images(layout_path, overwrite=overwrite)
        output_path = Path(payload["output_path"])
        relative_path = output_path.resolve().relative_to(PROJECT_ROOT).as_posix()

        return {
            "ok": True,
            "document_id": payload["document_id"],
            "output": {
                "name": "image_details",
                "absolute_path": str(output_path),
                "relative_path": relative_path,
                "size_bytes": output_path.stat().st_size,
            },
            "image_count": len(payload["images"]),
            "success_count": sum(item.get("status") == "success" for item in payload["images"]),
            "error_count": sum(item.get("status") == "error" for item in payload["images"]),
            "skipped_count": sum(item.get("status") == "skipped" for item in payload["images"]),
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("IMAGE UNDERSTANDING unexpected error")
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.get("/api/documents")
def list_documents() -> dict[str, Any]:
    from app.storage.vector_index import list_indexed_documents

    return {"documents": list_indexed_documents()}


@app.post("/api/build-text-index/{document_id}")
def build_text_index_api(document_id: str) -> dict[str, Any]:
    """Create and return a text-only chunk and embedding index."""
    from app.core.ollama import OllamaError
    from app.storage.vector_index import build_text_index

    blocks_path = resolve_path(settings.unified_dir) / document_id / "blocks.json"
    if not blocks_path.exists():
        raise HTTPException(status_code=404, detail="Unified blocks JSON not found")

    try:
        index_dir = build_text_index(document_id, blocks_path)
        import json
        meta = json.loads((index_dir / "text_meta.json").read_text(encoding="utf-8"))
        chunks = json.loads((index_dir / "text_chunks.json").read_text(encoding="utf-8"))
        return {
            "ok": True,
            "document_id": document_id,
            "index_type": "text_only",
            "meta": meta,
            "chunks": chunks,
            "paths": {
                "vectors": str((index_dir / "text_vectors.npy").resolve()),
                "chunks": str((index_dir / "text_chunks.json").resolve()),
                "meta": str((index_dir / "text_meta.json").resolve()),
            },
        }
    except OllamaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/search")
def search_document(
    document_id: str,
    q: str,
    k: int = 5,
    chunk_type: str | None = None,
) -> dict[str, Any]:
    from app.core.ollama import OllamaError
    from app.storage.vector_index import search

    if not q.strip():
        raise HTTPException(status_code=400, detail="Query must not be empty")

    try:
        results = search(document_id, q, max(1, min(k, 20)), chunk_type)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OllamaError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"ok": True, "query": q, "results": results}
