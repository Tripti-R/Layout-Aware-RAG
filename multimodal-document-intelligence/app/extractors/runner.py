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
import tempfile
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
    "mineru": "MinerU",
    "paddleocr": "PaddleOCR",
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

    if tool == "paddleocr":
        return _run_paddleocr(pdf_path)

    if tool == "pymupdf4llm":
        return _run_pymupdf4llm(pdf_path)

    if tool == "mineru":
        return _run_mineru(pdf_path)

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


def _run_paddleocr(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("PADDLEOCR start pdf=%s", pdf_path)
    # Paddle (Windows) can crash/throw unimplemented errors in the newer oneDNN/PIR executor path.
    # Disabling oneDNN makes PaddleOCR slower but much more stable on CPU-only Windows setups.
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    out_dir = _tool_output_dir("paddleocr")
    out_dir.mkdir(parents=True, exist_ok=True)

    document_id = _make_document_id(pdf_path)
    json_path = out_dir / f"{document_id}_paddleocr.json"

    # PaddleOCR itself depends on paddlepaddle; importing paddle first can
    # trigger Windows DLL load issues in some setups, so we rely on the
    # PaddleOCR import below for dependency validation.

    try:
        import pymupdf

        # PaddleOCR >= 3.7.0 imports optional benchmarking deps (torch)
        # from its top-level __init__. On Windows, that often crashes with a
        # WinError 127 DLL load error. We try the normal import first, then
        # fall back to importing the internal pipeline without executing
        # paddleocr/__init__.py.
        try:
            from paddleocr import PaddleOCR  # type: ignore
        except Exception:
            import importlib
            import importlib.util
            import types

            spec = importlib.util.find_spec("paddleocr")
            if spec is None or spec.submodule_search_locations is None:
                raise

            pkg = types.ModuleType("paddleocr")
            pkg.__path__ = list(spec.submodule_search_locations)
            sys.modules["paddleocr"] = pkg

            pipelines = importlib.import_module("paddleocr._pipelines")
            PaddleOCR = getattr(pipelines, "PaddleOCR")

    except Exception as exc:  # pragma: no cover
        logger.exception("PADDLEOCR import failed")
        raise ToolNotInstalledError(
            "PaddleOCR failed to import in the backend venv. "
            "Original error: "
            f"{exc}"
        ) from exc

    logger.info("PADDLEOCR init")
    ocr = PaddleOCR(use_angle_cls=True, lang="en")

    pages: list[dict[str, Any]] = []

    with pymupdf.open(pdf_path) as document:
        for page_index, page in enumerate(document):
            page_number = page_index + 1
            logger.info("PADDLEOCR render page=%s", page_number)

            image_path = out_dir / f"{document_id}_page_{page_number:04d}.png"
            pixmap = page.get_pixmap(
                dpi=settings.pdf_render_dpi,
                alpha=False,
            )
            pixmap.save(str(image_path))

            logger.info("PADDLEOCR ocr page=%s", page_number)
            try:
                ocr_result = ocr.ocr(str(image_path), cls=True)
            except TypeError:
                ocr_result = ocr.ocr(str(image_path))

            lines: list[dict[str, Any]] = []
            for block in ocr_result or []:
                for entry in block or []:
                    try:
                        bbox, (text, score) = entry
                    except Exception:
                        continue
                    lines.append(
                        {
                            "text": text,
                            "score": score,
                            "bbox": bbox,
                        }
                    )

            pages.append(
                {
                    "page_number": page_number,
                    "rendered_image": str(image_path.relative_to(PROJECT_ROOT)).replace(
                        "\\", "/"
                    ),
                    "line_count": len(lines),
                    "lines": lines,
                }
            )

    payload = {
        "document_id": document_id,
        "source": {"filename": pdf_path.name},
        "processing": {
            "tool": "PaddleOCR",
            "lang": "en",
            "render_dpi": settings.pdf_render_dpi,
        },
        "page_count": len(pages),
        "pages": pages,
    }

    logger.info("PADDLEOCR write json: %s", json_path)
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return document_id, [OutputFile("paddleocr_json", json_path)]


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


def _run_mineru(pdf_path: Path) -> tuple[str, list[OutputFile]]:
    logger.info("MINERU start pdf=%s", pdf_path)

    out_dir = _tool_output_dir("mineru")
    document_id = _make_document_id(pdf_path)
    run_dir = out_dir / document_id
    run_dir.mkdir(parents=True, exist_ok=True)

    executable_name = "mineru.exe" if os.name == "nt" else "mineru"
    python_dir = Path(sys.executable).resolve().parent
    candidates = [
        python_dir / executable_name,
        python_dir / "Scripts" / executable_name,
    ]
    mineru = next(
        (str(candidate) for candidate in candidates if candidate.exists()),
        shutil.which("mineru"),
    )

    if not mineru:
        raise ToolNotInstalledError(
            "MinerU CLI not found. Install with: pip install -U \"mineru[all]\""
        )

    server_status = subprocess.run(
        [mineru, "server", "status"],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )

    if "Server is not running" in (server_status.stdout or ""):
        subprocess.Popen(
            [mineru, "server", "start"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=(subprocess.DETACHED_PROCESS if os.name == "nt" else 0),
        )

    mineru_output_root = Path("C:/MinerU") if os.name == "nt" else Path(tempfile.gettempdir()) / "MinerU"
    mineru_output_root.mkdir(parents=True, exist_ok=True)
    temp_output = mineru_output_root / f"{document_id}.md"
    temp_output.unlink(missing_ok=True)

    completed = subprocess.run(
            [
                mineru,
                "parse",
                str(pdf_path),
                "--output",
                str(temp_output),
                "--tier",
                "flash",
                "--json",
                "--format",
                "markdown",
                "--wait",
                "600",
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )

    if temp_output.exists():
        target = run_dir / temp_output.name
        shutil.copy2(temp_output, target)
        temp_output.unlink(missing_ok=True)

    log_path = run_dir / "mineru_stdout.txt"
    log_path.write_text(
        (completed.stdout or "") + "\n\n" + (completed.stderr or ""),
        encoding="utf-8",
    )

    if completed.returncode != 0:
        raise ToolNotInstalledError(
            "MinerU failed to run. See mineru_stdout.txt in the output folder."
        )

    outputs: list[OutputFile] = [OutputFile("mineru_log", log_path)]
    md_files = sorted(run_dir.rglob("*.md"), key=lambda p: p.stat().st_size, reverse=True)
    json_files = sorted(
        (p for p in run_dir.rglob("*.json")),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if md_files:
        outputs.append(OutputFile("mineru_markdown", md_files[0]))
    if json_files:
        outputs.append(OutputFile("mineru_json", json_files[0]))

    return document_id, outputs
