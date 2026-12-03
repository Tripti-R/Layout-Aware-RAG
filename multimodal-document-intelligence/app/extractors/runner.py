from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from app.core.config import resolve_path, settings


PROJECT_ROOT = Path(__file__).resolve().parents[2]

logger = logging.getLogger("mdi.extractors")


class UnsupportedToolError(RuntimeError):
    pass


class ToolNotInstalledError(RuntimeError):
    pass


@dataclass(frozen=True)
class OutputFile:
    name: str
    absolute_path: Path

    def to_dict(self) -> dict[str, Any]:
        rel_path: Path | None
        try:
            rel_path = self.absolute_path.resolve().relative_to(PROJECT_ROOT)
        except Exception:
            rel_path = None

        return {
            "name": self.name,
            "absolute_path": str(self.absolute_path),
            "relative_path": (
                str(rel_path).replace("\\", "/")
                if rel_path is not None
                else str(self.absolute_path)
            ),
            "size_bytes": (
                self.absolute_path.stat().st_size
                if self.absolute_path.exists()
                else None
            ),
        }


SUPPORTED_TOOLS = {
    "docling": "Docling",
    "marker": "Marker",
    "pymupdf": "PyMuPDF",
    "pymupdf4llm": "PyMuPDF4LLM",
    "unstructured": "Unstructured",
}


def _safe_name(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = "".join(
        ch if ch.isalnum() or ch in "-_" else "_" for ch in stem
    )
    cleaned = cleaned.strip("_")
    return cleaned or "document"


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _tool_output_dir(tool: str) -> Path:
    return resolve_path(settings.processed_dir) / tool


def _make_document_id(pdf_path: Path) -> str:
    return f"{_safe_name(pdf_path.name)}_{_hash_file(pdf_path)}"


def run_extractor(tool: str, pdf_path: Path) -> tuple[str, list[OutputFile]]:
    """Run one extractor and return (document_id, output_files)."""

    logger.info("RUN start tool=%s pdf=%s", tool, pdf_path)

    tool = tool.lower().strip()
    if tool not in SUPPORTED_TOOLS:
        raise UnsupportedToolError(f"Unknown tool: {tool}")

    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError("Uploaded file must be a PDF")

    if tool == "pymupdf":
        return _run_pymupdf(pdf_path)

    if tool == "docling":
        return _run_docling(pdf_path)

    if tool == "unstructured":
        return _run_unstructured(pdf_path)

    if tool == "pymupdf4llm":
        return _run_pymupdf4llm(pdf_path)

    if tool == "marker":
        return _run_marker(pdf_path)

    raise UnsupportedToolError(f"Unknown tool: {tool}")


def _run_pymupdf(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    from app.parsers.pdf_native import process_pdf
    from app.layout.layout_analyzer import analyze_document
    from app.layout.semantic_grouper import group_document
    from app.udom.validator import validate_file

    out_dir = _tool_output_dir("pymupdf")
    out_dir.mkdir(parents=True, exist_ok=True)

    logger.info("PYMUPDF native start")
    native_path = process_pdf(
        pdf_path,
        output_dir=out_dir,
        dpi=settings.pdf_render_dpi,
        ocr_min_chars=settings.ocr_min_chars,
        ocr_language=settings.ocr_language,
    )
    logger.info("PYMUPDF native done: %s", native_path)

    logger.info("PYMUPDF layout start")
    layout_path = analyze_document(
        native_path,
        output_path=out_dir / f"{native_path.stem}_layout.json",
    )
    logger.info("PYMUPDF layout done: %s", layout_path)

    logger.info("PYMUPDF semantic start")
    semantic_path = group_document(
        layout_path,
        output_path=out_dir / f"{layout_path.stem}_semantic.json",
    )
    logger.info("PYMUPDF semantic done: %s", semantic_path)

    logger.info("PYMUPDF validation start")
    validation_path = out_dir / f"{semantic_path.stem}_validation.json"
    validate_file(semantic_path, output_path=validation_path)
    logger.info("PYMUPDF validation done: %s", validation_path)

    try:
        document_id = json.loads(native_path.read_text(encoding="utf-8")).get(
            "document_id"
        )
    except Exception:
        document_id = None

    outputs = [
        OutputFile("native", native_path),
        OutputFile("layout", layout_path),
        OutputFile("semantic", semantic_path),
        OutputFile("validation", validation_path),
    ]

    document_id = document_id or native_path.stem

    # Unified text document (+ figure descriptions) and vector index.
    from app.normalization.compose import compose
    from app.storage.vector_index import build_index

    logger.info("PYMUPDF compose start")
    md_path, blocks_path = compose(layout_path, pdf_path)
    outputs += [
        OutputFile("unified_markdown", md_path),
        OutputFile("unified_blocks", blocks_path),
    ]

    try:
        logger.info("PYMUPDF embeddings start")
        index_dir = build_index(document_id, blocks_path)
        outputs.append(OutputFile("vector_meta", index_dir / "meta.json"))
        outputs.append(OutputFile("vector_chunks", index_dir / "chunks.json"))
    except Exception as exc:  # Ollama down etc.: extraction results stay usable
        logger.warning("PYMUPDF indexing skipped: %s", exc)

    return document_id, outputs


def _run_docling(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("DOCLING start pdf=%s", pdf_path)

    out_dir = _tool_output_dir("docling")
    out_dir.mkdir(parents=True, exist_ok=True)

    document_id = _make_document_id(pdf_path)

    try:
        from docling.document_converter import DocumentConverter
    except Exception as exc:  # pragma: no cover
        raise ToolNotInstalledError(
            "Docling is not installed in the active Python environment. "
            "Install from requirement.txt and try again."
        ) from exc

    converter = DocumentConverter()
    result = converter.convert(pdf_path)

    # DoclingDocument (with export_to_dict / export_to_markdown) lives on `.document`.
    assembled = getattr(result, "document", None)
    if assembled is None:
        raise RuntimeError("Docling conversion returned no document")

    json_path = out_dir / f"{document_id}_docling.json"
    md_path = out_dir / f"{document_id}_docling.md"

    logger.info("DOCLING write json: %s", json_path)
    json_payload = assembled.export_to_dict()
    json_path.write_text(
        json.dumps(json_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    logger.info("DOCLING write markdown: %s", md_path)
    md_path.write_text(assembled.export_to_markdown(), encoding="utf-8")

    return document_id, [
        OutputFile("docling_json", json_path),
        OutputFile("docling_markdown", md_path),
    ]


def _run_unstructured(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("UNSTRUCTURED start pdf=%s", pdf_path)

    out_dir = _tool_output_dir("unstructured")
    out_dir.mkdir(parents=True, exist_ok=True)

    document_id = _make_document_id(pdf_path)
    json_path = out_dir / f"{document_id}_unstructured.json"

    try:
        from unstructured.partition.pdf import partition_pdf
    except Exception as exc:  # pragma: no cover
        raise ToolNotInstalledError(
            "Unstructured is not installed in the active Python environment. "
            "Install from requirement.txt and try again."
        ) from exc

    elements = partition_pdf(
        filename=str(pdf_path),
        strategy="fast",
        infer_table_structure=True,
    )

    serialized = []
    for el in elements:
        serialized.append(
            {
                "type": el.category,
                "text": getattr(el, "text", None),
                "metadata": el.metadata.to_dict()
                if getattr(el, "metadata", None) is not None
                else None,
            }
        )

    payload = {
        "document_id": document_id,
        "source": {"filename": pdf_path.name},
        "processing": {
            "tool": "Unstructured",
            "strategy": "fast",
            "infer_table_structure": True,
        },
        "element_count": len(serialized),
        "elements": serialized,
    }

    logger.info("UNSTRUCTURED write json: %s", json_path)
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return document_id, [OutputFile("unstructured_json", json_path)]


def _run_marker(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("MARKER start pdf=%s", pdf_path)

    out_dir = _tool_output_dir("marker")
    out_dir.mkdir(parents=True, exist_ok=True)

    document_id = _make_document_id(pdf_path)
    run_dir = out_dir / document_id
    run_dir.mkdir(parents=True, exist_ok=True)

    marker_single: str | None = None
    executable_name = "marker_single.exe" if os.name == "nt" else "marker_single"
    python_dir = Path(sys.executable).resolve().parent
    candidates = [
        python_dir / executable_name,
        python_dir / "Scripts" / executable_name,
    ]

    marker_single = next(
        (str(candidate) for candidate in candidates if candidate.exists()),
        shutil.which("marker_single"),
    )

    if not marker_single:
        raise ToolNotInstalledError(
            "Marker CLI not found (expected marker_single on PATH or in the venv). "
            "Install with: pip install marker-pdf"
        )

    logger.info("MARKER run: %s", marker_single)

    cmd = [
        marker_single,
        str(pdf_path),
        "--output_dir",
        str(run_dir),
        "--output_format",
        "markdown",
        "--mode",
        "fast",
    ]

    completed = subprocess.run(
        cmd,
        text=True,
        capture_output=True,
    )

    log_path = run_dir / "marker_stdout.txt"
    log_path.write_text(
        (completed.stdout or "") + "\n\n" + (completed.stderr or ""),
        encoding="utf-8",
    )

    if completed.returncode != 0:
        raise ToolNotInstalledError(
            "Marker failed to run. See marker_stdout.txt in the output folder."
        )

    md_files = sorted(
        run_dir.rglob("*.md"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    json_files = sorted(
        run_dir.glob("*.json"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )

    outputs: list[OutputFile] = [OutputFile("marker_log", log_path)]
    if md_files:
        outputs.append(OutputFile("marker_markdown", md_files[0]))
    if json_files:
        outputs.append(OutputFile("marker_json", json_files[0]))

    return document_id, outputs


def _run_pymupdf4llm(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("PYMUPDF4LLM start pdf=%s", pdf_path)

    try:
        import pymupdf4llm
    except Exception as exc:  # pragma: no cover
        raise ToolNotInstalledError(
            "pymupdf4llm is not installed. Install with: pip install pymupdf4llm"
        ) from exc

    out_dir = _tool_output_dir("pymupdf4llm")
    out_dir.mkdir(parents=True, exist_ok=True)

    document_id = _make_document_id(pdf_path)
    md_path = out_dir / f"{document_id}_pymupdf4llm.md"
    md_path.write_text(pymupdf4llm.to_markdown(str(pdf_path)), encoding="utf-8")

    return document_id, [OutputFile("pymupdf4llm_markdown", md_path)]