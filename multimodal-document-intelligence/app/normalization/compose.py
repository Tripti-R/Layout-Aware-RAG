"""Compose one unified, text-only document from a layout-analysis JSON.

Output per PDF:
    unified.md   - the "customised document": text, tables as markdown,
                   figures as vision-model descriptions, in reading order
    blocks.json  - the same content as ordered blocks, each keeping its
                   page, bbox, section and source element ids
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from app.core.config import resolve_path, settings
from app.normalization.text import normalize_extracted_text, join_fragmented_words
from app.layout.layout_analyzer import split_sentence_boundaries
from app.vision.describe import describe_figure

logger = logging.getLogger("mdi.compose")

SKIP_TYPES = {"empty", "page_furniture"}


def unwrap(text: str) -> str:
    """Join PDF hard line-wraps and normalize line-break hyphenation."""
    return normalize_extracted_text(text)


def table_to_markdown(table: dict) -> str:
    names = [c["name"] for c in table["columns"]]
    lines = [
        "| " + " | ".join(names) + " |",
        "|" + "---|" * len(names),
    ]
    for row in table["rows"]:
        lines.append("| " + " | ".join(c["text"] for c in row["cells"]) + " |")
    caption = table.get("caption")
    return (f"**{caption}**\n" if caption else "") + "\n".join(lines)


def _merge_continuous_elements(elements: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for element in elements:
        if not merged:
            merged.append(dict(element))
            continue

        previous = merged[-1]
        if previous.get("type") not in {"paragraph", "affiliation"}:
            merged.append(dict(element))
            continue
        if element.get("type") not in {"paragraph", "affiliation"}:
            merged.append(dict(element))
            continue

        previous_text = str(previous.get("text") or "").strip()
        current_text = str(element.get("text") or "").strip()
        previous_bbox = previous.get("bbox") or []
        current_bbox = element.get("bbox") or []
        gap = (
            current_bbox[1] - previous_bbox[3]
            if len(previous_bbox) == 4 and len(current_bbox) == 4
            else 999
        )
        if previous_text and current_text and previous_text[-1] not in ".!?:" and gap <= 25:
            combined = dict(previous)
            combined["text"] = join_fragmented_words(previous_text, current_text)
            combined["source_block_ids"] = list(dict.fromkeys(
                (previous.get("source_block_ids") or []) + (element.get("source_block_ids") or [])
            ))
            combined["bbox"] = [
                min(previous_bbox[0], current_bbox[0]),
                min(previous_bbox[1], current_bbox[1]),
                max(previous_bbox[2], current_bbox[2]),
                max(previous_bbox[3], current_bbox[3]),
            ]
            merged[-1] = combined
        else:
            merged.append(dict(element))
    return merged


def _figure_block(element, page_number, pdf_path, fig_dir, captions):
    caption = captions.get(element.get("caption_element_id"))
    info = None

    if settings.enable_vlm:
        try:
            info = describe_figure(pdf_path, page_number, element["bbox"], fig_dir, caption)
        except Exception as exc:  # keep ingesting when Ollama is down
            logger.warning("figure p%s not described: %s", page_number, exc)
            info = {"kind": "other", "description": "", "key_data": "", "vlm_error": str(exc)}
        if info is None:
            return None  # logo / tiny decoration
    else:
        info = {"kind": "other", "description": "", "key_data": ""}

    parts = [f"[Figure, page {page_number}, {info['kind']}]"]
    if caption:
        parts.append(caption)
    if info["description"]:
        parts.append(info["description"])
    if info["key_data"]:
        parts.append(f"Data: {info['key_data']}")

    return {
        "type": "figure",
        "text": " ".join(parts),
        "image_file": info.get("image_file"),
        "figure_kind": info["kind"],
        "image_description": info["description"],
        "caption": caption,
        "image_caption_match_confidence": element.get("caption_match_confidence"),
    }


def compose(layout_path: Path, pdf_path: Path) -> tuple[Path, Path]:
    layout = json.loads(Path(layout_path).read_text(encoding="utf-8"))
    document_id = layout["document_id"]
    out_dir = resolve_path(settings.unified_dir) / document_id
    fig_dir = out_dir / "figures"

    blocks: list[dict] = []

    for page in layout["pages"]:
        page_number = page["page_number"]
        elements = list(page["elements"])

        # Mixed-content single-column pages can contain a side figure. Keep
        # the left text region intact before placing right-side figures.
        page_width = 612.0
        mid = page_width / 2
        left: list[dict] = []
        right: list[dict] = []
        full_width: list[dict] = []
        for element in elements:
            bbox = element.get("bbox") or [0, 0, 0, 0]
            element_width = bbox[2] - bbox[0] if len(bbox) == 4 else 0
            center_x = (bbox[0] + bbox[2]) / 2 if len(bbox) == 4 else mid
            if element_width >= page_width * 0.60:
                full_width.append(element)
            elif center_x < mid:
                left.append(element)
            else:
                right.append(element)
        if left and right:
            key = lambda e: ((e.get("bbox") or [0, 0, 0, 0])[1], (e.get("bbox") or [0, 0, 0, 0])[0])
            elements = sorted(full_width, key=key) + sorted(left, key=key) + sorted(right, key=key)

        elements = _merge_continuous_elements(elements)

        # Match standalone caption-like paragraphs geometrically even if the
        # layout classifier did not classify them as figure_caption.
        for figure in (e for e in elements if e["type"] == "figure"):
            if figure.get("caption_element_id"):
                continue
            fx0, fy0, fx1, fy1 = figure["bbox"]
            candidates = []
            for candidate in elements:
                text = str(candidate.get("text") or "")
                if not re.search(r"(?i)\b(figure|shows|touches down|sky crane|rover|view|illustration)\b", text):
                    continue
                cx0, cy0, cx1, cy1 = candidate["bbox"]
                gap = cy0 - fy1
                overlap = max(0.0, min(fx1, cx1) - max(fx0, cx0)) / max(1.0, fx1 - fx0)
                proximity = max(0.0, 1.0 - abs(gap) / 70.0)
                if -70 <= gap <= 70:
                    candidates.append((0.35 * overlap + 0.35 * proximity + 0.30, candidate))
            if candidates:
                candidates.sort(key=lambda item: item[0], reverse=True)
                figure["caption_element_id"] = candidates[0][1]["element_id"]
                figure["caption_match_confidence"] = round(min(1.0, candidates[0][0]), 3)
        caption_elements = {
            e["element_id"]: e
            for e in elements
            if e["type"] == "figure_caption"
        }
        captions = {k: unwrap(v["text"]) for k, v in caption_elements.items()}
        # A caption that belongs to a figure is written inside the figure block.
        figure_captions = {
            e["caption_element_id"]
            for e in elements
            if e["type"] == "figure" and e.get("caption_element_id") in caption_elements
        }

        for element in elements:
            kind = element["type"]
            if kind in SKIP_TYPES or element["element_id"] in figure_captions:
                continue

            extra: dict = {}
            if kind == "table":
                text, ids = table_to_markdown(element), element["source_element_ids"]
            elif kind == "figure":
                figure = _figure_block(element, page_number, Path(pdf_path), fig_dir, captions)
                if figure is None:
                    continue
                text, ids = figure["text"], [element["element_id"]]
                extra = {
                    k: figure[k]
                    for k in (
                        "image_file",
                        "figure_kind",
                        "image_description",
                        "caption",
                        "image_caption_match_confidence",
                    )
                }
                caption_id = element.get("caption_element_id")
                if caption_id in caption_elements:
                    ids.append(caption_id)
                    element = {
                        **element,
                        "bbox": [
                            min(element["bbox"][0], caption_elements[caption_id]["bbox"][0]),
                            min(element["bbox"][1], caption_elements[caption_id]["bbox"][1]),
                            max(element["bbox"][2], caption_elements[caption_id]["bbox"][2]),
                            max(element["bbox"][3], caption_elements[caption_id]["bbox"][3]),
                        ],
                    }
            else:
                text = unwrap(element.get("text") or "")
                ids = [element["element_id"]]
                if not text:
                    continue
                if kind == "list_item":
                    text = f"- {text}"
                elif kind == "document_title":
                    text = f"# {text}"
                elif kind == "section_heading":
                    text = f"## {text}"
                if kind in {"paragraph", "affiliation", "list_item"}:
                    extra["sentences"] = split_sentence_boundaries(text)

            blocks.append({
                "type": kind,
                "text": text,
                "page": page_number,
                "bbox": element.get("bbox"),
                "section": element.get("section"),
                "element_ids": ids,
                **extra,
            })

    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "unified.md"
    blocks_path = out_dir / "blocks.json"
    md_path.write_text("\n\n".join(b["text"] for b in blocks), encoding="utf-8")
    blocks_path.write_text(json.dumps(blocks, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("composed %s blocks for %s", len(blocks), document_id)
    return md_path, blocks_path
