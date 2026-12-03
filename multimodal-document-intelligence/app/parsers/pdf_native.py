
from pathlib import Path
import argparse
import hashlib
import json
import re

import pymupdf

from app.core.config import PROJECT_ROOT, resolve_path, settings


def _rel(path: Path) -> str:
    """Path relative to the project root when possible, else absolute."""
    try:
        return str(Path(path).resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def safe_name(filename: str) -> str:
    """Create a filesystem-safe document name."""
    name = Path(filename).stem
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name)
    return name.strip("_") or "document"


def extract_text_block(block: dict) -> dict:
    """Preserve text, lines, spans, fonts, and coordinates."""
    lines = []
    line_texts = []

    for line_index, line in enumerate(block.get("lines", [])):
        spans = []

        for span in line.get("spans", []):
            spans.append({
                "text": span.get("text", ""),
                "font": span.get("font"),
                "font_size": span.get("size"),
                "font_flags": span.get("flags"),
                "bbox": span.get("bbox"),
            })

        text = "".join(span["text"] for span in spans)
        line_texts.append(text)

        lines.append({
            "line_index": line_index,
            "bbox": line.get("bbox"),
            "text": text,
            "spans": spans,
        })

    return {
        "type": "text",
        "bbox": block.get("bbox"),
        "text": "\n".join(line_texts),
        "lines": lines,
    }


def _norm_cell(value) -> str:
    return " ".join(str(value or "").split())


def _overlap_ratio(inner, outer) -> float:
    """Fraction of `inner` that lies inside `outer` (both x0,y0,x1,y1)."""
    ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    if ix1 <= ix0 or iy1 <= iy0 or area <= 0:
        return 0.0
    return ((ix1 - ix0) * (iy1 - iy0)) / area


def extract_native_tables(page) -> list[dict]:
    """Tables detected by PyMuPDF (ruled and well-aligned tables)."""
    tables = []
    try:
        finder = page.find_tables()
    except Exception:
        return tables

    for index, table in enumerate(finder.tables):
        try:
            rows = [[_norm_cell(c) for c in row] for row in table.extract()]
        except Exception:
            continue
        rows = [r for r in rows if any(r)]
        if len(rows) < 2 or max(len(r) for r in rows) < 2:
            continue
        tables.append({
            "table_index": index,
            "bbox": list(table.bbox),
            "rows": rows,
        })
    return tables


def extract_vector_figures(page, table_boxes, image_boxes,
                           min_w=80.0, min_h=60.0) -> list[dict]:
    """Vector graphics (charts/diagrams) that are not embedded images."""
    figures = []
    try:
        clusters = page.cluster_drawings()
    except Exception:
        return figures

    for rect in clusters:
        box = [rect.x0, rect.y0, rect.x1, rect.y1]
        if (box[2] - box[0]) < min_w or (box[3] - box[1]) < min_h:
            continue
        if any(_overlap_ratio(box, t) > 0.5 for t in table_boxes):
            continue
        if any(_overlap_ratio(box, i) > 0.5 for i in image_boxes):
            continue
        figures.append({"bbox": box})
    return figures


def process_pdf(
    pdf_path: str | Path,
    output_dir: Path | None = None,
    dpi: int = 200,
    ocr_min_chars: int = 20,
    ocr_language: str = "eng",
) -> Path:
    """Extract native PDF content, images, and page renderings."""

    pdf_path = Path(pdf_path).resolve()

    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError("Input file must be a PDF.")

    if dpi <= 0:
        raise ValueError("DPI must be greater than zero.")

    output_dir = Path(output_dir) if output_dir else resolve_path(settings.processed_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    document_name = safe_name(pdf_path.name)
    file_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()[:12]
    document_id = f"{document_name}_{file_hash}"

    image_dir = resolve_path(settings.page_images_dir) / document_id
    asset_dir = resolve_path(settings.assets_dir) / document_id

    image_dir.mkdir(parents=True, exist_ok=True)
    asset_dir.mkdir(parents=True, exist_ok=True)

    pages_data = []

    with pymupdf.open(pdf_path) as document:

        metadata = document.metadata or {}

        for page_index, page in enumerate(document):
            page_number = page_index + 1

            page_image_path = image_dir / f"page_{page_number:04d}.png"

            pixmap = page.get_pixmap(dpi=dpi, alpha=False)
            pixmap.save(str(page_image_path))

            ocr_used = False
            if len(page.get_text().strip()) < ocr_min_chars:
                # Scanned / image-only page: OCR it with PyMuPDF's Tesseract hook.
                # Output keeps the same block/line/span structure as native text.
                try:
                    textpage = page.get_textpage_ocr(
                        dpi=300, language=ocr_language, full=True
                    )
                    page_dict = page.get_text("dict", sort=False, textpage=textpage)
                    ocr_used = True
                except Exception as exc:
                    print(f"OCR unavailable for page {page_number}: {exc}")
                    page_dict = page.get_text("dict", sort=False)
            else:
                page_dict = page.get_text("dict", sort=False)

            elements = []

            for block_index, block in enumerate(page_dict["blocks"]):

                if block.get("type") == 0:
                    element = extract_text_block(block)

                elif block.get("type") == 1:
                    extension = block.get("ext", "bin")
                    image_name = (
                        f"page_{page_number:04d}_"
                        f"image_{block_index:04d}.{extension}"
                    )
                    image_path = asset_dir / image_name

                    image_bytes = block.get("image")
                    if image_bytes:
                        image_path.write_bytes(image_bytes)

                    element = {
                        "type": "image",
                        "bbox": block.get("bbox"),
                        "width": block.get("width"),
                        "height": block.get("height"),
                        "image_path": _rel(image_path),
                    }

                else:
                    continue

                element["element_id"] = (
                    f"p{page_number:04d}_e{block_index:04d}"
                )
                element["source_block_index"] = block_index

                elements.append(element)

            native_tables = extract_native_tables(page)
            table_boxes = [t["bbox"] for t in native_tables]
            image_boxes = [
                e["bbox"] for e in elements
                if e["type"] == "image" and e.get("bbox")
            ]

            next_index = len(page_dict["blocks"])
            for offset, fig in enumerate(
                extract_vector_figures(page, table_boxes, image_boxes)
            ):
                elements.append({
                    "type": "vector_figure",
                    "bbox": fig["bbox"],
                    "element_id": f"p{page_number:04d}_e{next_index + offset:04d}",
                    "source_block_index": next_index + offset,
                })

            pages_data.append({
                "page_number": page_number,
                "ocr_used": ocr_used,
                "tables": native_tables,
                "width": page.rect.width,
                "height": page.rect.height,
                "rotation": page.rotation,
                "coordinate_system": (
                    "PyMuPDF page coordinates: points, "
                    "origin at top-left"
                ),
                "rendered_image": _rel(page_image_path),
                "elements": elements,
            })

    result = {
        "document_id": document_id,
        "source": {
            "filename": pdf_path.name,
            "sha256": file_hash,
        },
        "metadata": metadata,
        "processing": {
            "parser": "PyMuPDF",
            "parser_version": pymupdf.__version__,
            "render_dpi": dpi,
            "extraction_type": "native_pdf_extraction",
        },
        "page_count": len(pages_data),
        "pages": pages_data,
    }

    output_path = output_dir / f"{document_id}_native.json"

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print(f"PDF processed successfully: {pdf_path.name}")
    print(f"Pages extracted: {len(pages_data)}")
    print(f"JSON output: {output_path}")
    print(f"Page images: {image_dir}")
    print(f"Extracted images: {asset_dir}")

    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Extract native PDF content using PyMuPDF."
    )

    parser.add_argument("pdf", help="Path to the input PDF")
    parser.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="Page rendering DPI (default: 200)",
    )

    args = parser.parse_args()
    process_pdf(args.pdf, dpi=args.dpi)


if __name__ == "__main__":
    main()
