"""Minimal Ollama HTTP client (no third-party dependency)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request

from app.core.config import settings


class OllamaError(RuntimeError):
    pass


def _post(path: str, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(
        f"{settings.ollama_url}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise OllamaError(f"Ollama {path} returned {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise OllamaError(
            f"Cannot reach Ollama at {settings.ollama_url} ({exc}). "
            "Is `ollama serve` running and the model pulled?"
        ) from exc


def embed(texts: list[str]) -> list[list[float]]:
    """Embed a batch of texts with the configured embedding model."""
    if not texts:
        return []
    data = _post("/api/embed", {"model": settings.embedding_model, "input": texts})
    vectors = data.get("embeddings")
    if not vectors or len(vectors) != len(texts):
        raise OllamaError("Ollama returned an unexpected number of embeddings")
    return vectors


def describe_image(png: bytes, prompt: str) -> str:
    """Ask the configured vision model about one PNG image."""
    body = {
        "model": settings.vision_model,
        "stream": False,
        "options": {"temperature": 0},
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [base64.b64encode(png).decode("ascii")],
            }
        ],
    }
    data = _post("/api/chat", body)
    return (data.get("message", {}).get("content") or "").strip()
