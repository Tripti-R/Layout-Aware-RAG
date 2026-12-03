"""Main orchestration for independent unified-document reconstruction."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT
from app.reconstruction.assembler import assemble_document
from app.reconstruction.discovery import SourceDiscovery
from app.reconstruction.matcher import match_and_deduplicate
from app.reconstruction.normalizer import (
    normalize_layout,
    normalize_native_document,
    normalize_supplementary,
)
from app.reconstruction.reading_order import reconstruct_reading_order
from app.reconstruction.validator import validate_document


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    json.loads(serialized)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(serialized, encoding="utf-8")
    os.replace(temporary, path)


def reconstruct_document(
    document_id: str,
    processing_dir: str,
    output_path: str | None = None,
    *,
    text_similarity_threshold: float = 0.88,
    bbox_overlap_threshold: float = 0.80,
) -> dict:
    """Reconstruct one canonical document without rerunning extraction tools."""
    processing_path = Path(processing_dir)
    if not processing_path.is_absolute():
        processing_path = PROJECT_ROOT / processing_path
    processing_path = processing_path.resolve()

    discovery = SourceDiscovery(document_id, processing_path)
    discovered = discovery.discover()
    available = discovered["available"]

    layout_source = available.get("layout")
    native_source = available.get("native")
    vision_source = available.get("vision")

    if layout_source:
        elements, page_map, unmapped = normalize_layout(
            layout_source,
            native_source,
            vision_source,
        )
    elif native_source:
        elements, page_map, unmapped = normalize_native_document(native_source)
    else:
        elements, page_map, unmapped = [], {}, []

    supplement_candidates: list[dict] = []
    for source_key in ("docling", "unstructured", "marker"):
        supplement_candidates.extend(normalize_supplementary(source_key, available.get(source_key)))

    elements, duplicates_resolved, unmatched_supplements = match_and_deduplicate(
        elements,
        supplement_candidates,
        text_similarity_threshold=text_similarity_threshold,
        bbox_overlap_threshold=bbox_overlap_threshold,
    )

    unmapped.extend(unmatched_supplements)

    elements, reading_warnings = reconstruct_reading_order(elements, page_map)
    reading_warnings.extend(discovered["warnings"])

    canonical = assemble_document(
        document_id=document_id,
        document_sources=available,
        page_map=page_map,
        elements=elements,
        unmapped=unmapped,
        reading_warnings=reading_warnings,
    )

    canonical["processing"]["statistics"]["duplicates_resolved"] = duplicates_resolved

    layout_data = layout_source["data"] if layout_source else None
    native_data = native_source["data"] if native_source else None
    expected_page_count = (
        layout_data.get("page_count")
        if layout_data else
        native_data.get("page_count") if native_data else None
    )

    validation = validate_document(canonical, expected_page_count)
    canonical["processing"]["validation"] = validation

    if output_path:
        final_output = Path(output_path)
        if not final_output.is_absolute():
            final_output = PROJECT_ROOT / final_output
        final_output = final_output.resolve()
    else:
        if processing_path.name.lower() in {"pymupdf", "pymopdf"}:
            final_output = processing_path / f"{document_id}_document.json"
        else:
            final_output = processing_path / "pymupdf" / f"{document_id}_document.json"

    canonical["processing"]["output_path"] = str(final_output)
    _atomic_write_json(final_output, canonical)
    return canonical


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Reconstruct a canonical document from existing source outputs")
    parser.add_argument("document_id")
    parser.add_argument("--processing-dir", default="data/processed")
    parser.add_argument("--output")
    parser.add_argument("--text-similarity", type=float, default=0.88)
    parser.add_argument("--bbox-overlap", type=float, default=0.80)
    args = parser.parse_args()

    result = reconstruct_document(
        args.document_id,
        args.processing_dir,
        args.output,
        text_similarity_threshold=args.text_similarity,
        bbox_overlap_threshold=args.bbox_overlap,
    )
    print(json.dumps({
        "document_id": args.document_id,
        "output_path": result["processing"]["output_path"],
        "validation_status": result["processing"]["validation"]["status"],
        "statistics": result["processing"]["statistics"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
