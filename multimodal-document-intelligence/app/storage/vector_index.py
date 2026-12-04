"""Embed chunks with Ollama and keep a small, inspectable vector index.

Files per document (data/vectors/<document_id>/):
    vectors.npy   float32, L2-normalised, shape (n_chunks, dim)
    chunks.json   chunk text + provenance (page, bboxes, element ids)
    meta.json     embedding model, dimension, counts
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path

import numpy as np

from app.core.config import resolve_path, settings
from app.core.ollama import embed
from app.normalization.chunker import build_chunks

logger = logging.getLogger("mdi.index")

BATCH_SIZE = 16


def _index_dir(document_id: str) -> Path:
    return resolve_path(settings.vectors_dir) / document_id


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def build_index(document_id: str, blocks_path: Path) -> Path:
    blocks = json.loads(Path(blocks_path).read_text(encoding="utf-8"))
    title_block = next((b for b in blocks if b["type"] == "document_title"), None)
    doc_title = title_block["text"].lstrip("# ").strip() if title_block else document_id

    chunks = build_chunks(
        blocks,
        document_id,
        doc_title,
        settings.chunk_max_chars,
        settings.chunk_overlap_chars,
    )
    if not chunks:
        raise ValueError("No chunks produced; the document has no extractable content")

    vectors: list[list[float]] = []
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = [settings.embedding_doc_prefix + c["text"] for c in chunks[start:start + BATCH_SIZE]]
        vectors.extend(embed(batch))

    matrix = _normalise(np.asarray(vectors, dtype="float32"))
    out = _index_dir(document_id)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "vectors.npy", matrix)
    (out / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "meta.json").write_text(json.dumps({
        "document_id": document_id,
        "embedding_model": settings.embedding_model,
        "dimension": int(matrix.shape[1]),
        "chunk_count": len(chunks),
        "chunk_types": dict(Counter(c["chunk_type"] for c in chunks)),
    }, indent=2), encoding="utf-8")
    logger.info("indexed %s chunks for %s", len(chunks), document_id)
    return out


def build_text_index(document_id: str, blocks_path: Path) -> Path:
    """Build only text embeddings and text chunk metadata."""
    from app.normalization.chunker import build_text_chunks

    blocks = json.loads(Path(blocks_path).read_text(encoding="utf-8"))
    title_block = next((b for b in blocks if b["type"] == "document_title"), None)
    doc_title = title_block["text"].lstrip("# ").strip() if title_block else document_id

    chunks = build_text_chunks(
        blocks,
        document_id,
        doc_title,
        settings.chunk_max_chars,
        settings.chunk_overlap_chars,
    )
    if not chunks:
        raise ValueError("No text chunks produced")

    vectors: list[list[float]] = []
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = [
            settings.embedding_doc_prefix + chunk["text"]
            for chunk in chunks[start:start + BATCH_SIZE]
        ]
        vectors.extend(embed(batch))

    matrix = _normalise(np.asarray(vectors, dtype="float32"))
    out = _index_dir(document_id)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "text_vectors.npy", matrix)
    (out / "text_chunks.json").write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out / "text_meta.json").write_text(
        json.dumps({
            "document_id": document_id,
            "embedding_model": settings.embedding_model,
            "dimension": int(matrix.shape[1]),
            "chunk_count": len(chunks),
            "chunk_types": {"text": len(chunks)},
            "index_type": "text_only",
        }, indent=2),
        encoding="utf-8",
    )
    logger.info("indexed %s text-only chunks for %s", len(chunks), document_id)
    return out


def list_indexed_documents() -> list[dict]:
    root = resolve_path(settings.vectors_dir)
    if not root.exists():
        return []
    return [
        json.loads(meta.read_text(encoding="utf-8"))
        for meta in sorted(root.glob("*/meta.json"))
    ]


def search(document_id: str, query: str, k: int = 5, chunk_type: str | None = None) -> list[dict]:
    directory = _index_dir(document_id)
    if not (directory / "vectors.npy").exists():
        raise FileNotFoundError(f"No index for document '{document_id}'")

    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    if meta["embedding_model"] != settings.embedding_model:
        raise ValueError(
            f"Index was built with '{meta['embedding_model']}' but the configured model is "
            f"'{settings.embedding_model}'. Re-ingest the document."
        )

    matrix = np.load(directory / "vectors.npy")
    chunks = json.loads((directory / "chunks.json").read_text(encoding="utf-8"))
    query_vec = _normalise(
        np.asarray(embed([settings.embedding_query_prefix + query]), dtype="float32")
    )[0]

    scores = matrix @ query_vec
    results = []
    for index in np.argsort(-scores):
        chunk = chunks[int(index)]
        if chunk_type and chunk["chunk_type"] != chunk_type:
            continue
        results.append({**chunk, "score": round(float(scores[index]), 4)})
        if len(results) >= k:
            break
    return results
