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
from app.vision.describe import describe_figure

logger = logging.getLogger("mdi.compose")

SKIP_TYPES = {"empty", "page_furniture"}


def unwrap(text: str) -> str:
    """Join PDF hard line-wraps inside a paragraph (and repair hyphenation)."""
    text = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)
    return re.sub(r"\s*\n\s*", " ", text).strip()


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
    }


def compose(layout_path: Path, pdf_path: Path) -> tuple[Path, Path]:
    layout = json.loads(Path(layout_path).read_text(encoding="utf-8"))
    document_id = layout["document_id"]
    out_dir = resolve_path(settings.unified_dir) / document_id
    fig_dir = out_dir / "figures"

    blocks: list[dict] = []

    for page in layout["pages"]:
        page_number = page["page_number"]
        caption_elements = {
            e["element_id"]: e
            for e in page["elements"]
            if e["type"] == "figure_caption"
        }
        captions = {k: unwrap(v["text"]) for k, v in caption_elements.items()}
        # A caption that belongs to a figure is written inside the figure block.
        figure_captions = {
            e["caption_element_id"]
            for e in page["elements"]
            if e["type"] == "figure" and e.get("caption_element_id") in caption_elements
        }

        for element in page["elements"]:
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
                extra = {k: figure[k] for k in ("image_file", "figure_kind")}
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
