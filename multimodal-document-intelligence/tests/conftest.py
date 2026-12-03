import re
import zlib

import numpy as np
import pytest

from tests.make_sample_pdf import build


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory):
    return build(tmp_path_factory.mktemp("pdf") / "sample_report.pdf")


def fake_embed(texts, dim=512):
    """Deterministic bag-of-words embedding so retrieval is testable without Ollama."""
    drop = {"search_document", "search_query"}
    out = []
    for text in texts:
        vec = np.zeros(dim, dtype="float32")
        for token in re.findall(r"[a-z0-9]+", text.lower().replace("_", "")):
            if token in {"searchdocument", "searchquery"} or token in drop:
                continue
            vec[zlib.crc32(token.encode()) % dim] += 1.0
        out.append(vec.tolist())
    return out


def fake_describe(pdf_path, page_number, bbox, cache_dir, caption=None):
    if caption and "segments" in caption.lower():
        return {"kind": "photo", "description": "A solid green block standing in for a customer segment illustration.",
                "key_data": "", "image_file": "fake.png"}
    return {"kind": "chart", "description": "Bar chart comparing model accuracy for three classifiers.",
            "key_data": "Gradient Boosting has the tallest bar", "image_file": "fake.png"}


@pytest.fixture()
def pipeline_env(tmp_path, monkeypatch):
    """Route all outputs to tmp and replace Ollama calls with fakes."""
    from app.core import config
    monkeypatch.setattr(config.settings, "unified_dir", tmp_path / "unified")
    monkeypatch.setattr(config.settings, "vectors_dir", tmp_path / "vectors")
    monkeypatch.setattr(config.settings, "page_images_dir", tmp_path / "page_images")
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    monkeypatch.setattr("app.normalization.compose.describe_figure", fake_describe)
    monkeypatch.setattr("app.storage.vector_index.embed", fake_embed)
    return tmp_path
