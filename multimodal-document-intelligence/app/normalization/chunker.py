"""Heading-aware chunking of unified blocks, keeping provenance."""
from __future__ import annotations

import re

HEADING_TYPES = {"section_heading", "document_title"}
STANDALONE_TYPES = {"table", "figure"}


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def split_long_text(text: str, max_chars: int, overlap_chars: int = 0) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    pieces, current = [], ""
    for sentence in _sentences(text):
        if current and len(current) + len(sentence) + 1 > max_chars:
            pieces.append(current)
            current = current[-overlap_chars:].strip() if overlap_chars else ""
        current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def split_table_markdown(markdown: str, max_chars: int) -> list[str]:
    """Split a big table by rows and repeat its header in every part."""
    if len(markdown) <= max_chars:
        return [markdown]
    lines = markdown.split("\n")
    sep = next((i for i, l in enumerate(lines) if set(l) <= {"|", "-"} and "-" in l), None)
    if sep is None or sep < 1:
        return [markdown]
    head, rows = lines[: sep + 1], lines[sep + 1:]
    parts, current = [], []
    for row in rows:
        if current and len("\n".join(head + current + [row])) > max_chars:
            parts.append("\n".join(head + current))
            current = []
        current.append(row)
    if current:
        parts.append("\n".join(head + current))
    return parts


def build_chunks(
    blocks: list[dict],
    document_id: str,
    doc_title: str,
    max_chars: int = 1200,
    overlap_chars: int = 120,
) -> list[dict]:
    chunks: list[dict] = []
    buffer: list[dict] = []

    def header(section):
        return f"{doc_title} > {section}\n" if section else f"{doc_title}\n"

    def emit(text, chunk_type, members):
        chunks.append({
            "chunk_id": f"{document_id}_c{len(chunks):05d}",
            "document_id": document_id,
            "chunk_type": chunk_type,
            "text": header(members[0].get("section")) + text,
            "section": members[0].get("section"),
            "page_start": min(m["page"] for m in members),
            "page_end": max(m["page"] for m in members),
            "boxes": [{"page": m["page"], "bbox": m["bbox"]} for m in members if m.get("bbox")],
            "element_ids": [i for m in members for i in m["element_ids"]],
            "image_file": next((m["image_file"] for m in members if m.get("image_file")), None),
            "sentences": [
                sentence
                for member in members
                for sentence in member.get("sentences", [])
            ],
        })

    def flush():
        if not buffer:
            return
        body = "\n".join(b["text"] for b in buffer)
        for piece in split_long_text(body, max_chars, overlap_chars):
            emit(piece, "text", buffer)
        buffer.clear()

    for block in blocks:
        kind = block["type"]
        if kind in STANDALONE_TYPES:
            flush()
            pieces = (
                split_table_markdown(block["text"], max_chars * 2)
                if kind == "table" else [block["text"]]
            )
            for piece in pieces:
                emit(piece, kind, [block])
        elif kind in HEADING_TYPES:
            flush()
            buffer.append(block)
        else:
            if buffer and sum(len(b["text"]) for b in buffer) + len(block["text"]) > max_chars:
                flush()  # the section name is re-added to every chunk header
            buffer.append(block)
    flush()
    return chunks


def build_text_chunks(
    blocks: list[dict],
    document_id: str,
    doc_title: str,
    max_chars: int = 1200,
    overlap_chars: int = 120,
) -> list[dict]:
    """Build text-only chunks while excluding figures and tables."""
    text_blocks = [
        block
        for block in blocks
        if block.get("type") not in {"figure", "table"}
    ]
    return build_chunks(
        text_blocks,
        document_id,
        doc_title,
        max_chars,
        overlap_chars,
    )
