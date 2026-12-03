from __future__ import annotations

from pathlib import Path
import logging
from typing import Any
import uuid

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.extractors.runner import (
    OutputFile,
    SUPPORTED_TOOLS,
    ToolNotInstalledError,
    UnsupportedToolError,
    run_extractor,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ORIGINALS_DIR = PROJECT_ROOT / settings.originals_dir
PROCESSED_DIR = PROJECT_ROOT / settings.processed_dir


logging.basicConfig(level=logging.INFO, format='[%(asctime)s] %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('mdi.api')


app = FastAPI(title=settings.project_name)

# React dev servers default to 5173 (Vite) and 3000 (CRA)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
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

