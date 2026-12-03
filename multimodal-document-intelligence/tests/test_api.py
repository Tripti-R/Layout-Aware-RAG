import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(pipeline_env, monkeypatch):
    from app.api import server
    from app.core import config

    monkeypatch.setattr(config.settings, "processed_dir", pipeline_env / "processed")
    monkeypatch.setattr(server, "ORIGINALS_DIR", pipeline_env / "originals")
    monkeypatch.setattr(server, "PROCESSED_DIR", pipeline_env / "processed")
    return TestClient(server.app)


def test_process_then_search_end_to_end(client, sample_pdf):
    with sample_pdf.open("rb") as f:
        response = client.post("/api/process/pymupdf", files={"file": ("sample_report.pdf", f, "application/pdf")})
    assert response.status_code == 200, response.text
    body = response.json()
    names = [o["name"] for o in body["outputs"]]
    assert {"layout", "unified_markdown", "unified_blocks", "vector_meta"} <= set(names)

    docs = client.get("/api/documents").json()["documents"]
    assert [d["document_id"] for d in docs] == [body["document_id"]]
    assert docs[0]["chunk_types"].keys() >= {"text", "table", "figure"}

    hit = client.get("/api/search", params={"document_id": body["document_id"], "q": "Gradient Boosting 0.93 0.92 0.90", "k": 2})
    assert hit.status_code == 200
    top = hit.json()["results"][0]
    assert top["chunk_type"] == "table" and top["page_start"] == 2 and top["boxes"][0]["bbox"]


def test_search_errors(client):
    assert client.get("/api/search", params={"document_id": "missing", "q": "x"}).status_code == 404
    assert client.get("/api/search", params={"document_id": "missing", "q": "  "}).status_code == 400


def test_upload_rejects_non_pdf_and_oversize(client, monkeypatch):
    assert client.post("/api/process/pymupdf", files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 400
    from app.core import config
    monkeypatch.setattr(config.settings, "max_upload_mb", 0)
    assert client.post("/api/process/pymupdf", files={"file": ("a.pdf", b"%PDF-1.4 data", "application/pdf")}).status_code == 413
