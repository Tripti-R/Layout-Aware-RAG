import json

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


def test_reconstruction_api_is_independent(client, pipeline_env, monkeypatch):
    from app.api import server

    monkeypatch.setattr(server, "PROCESSED_DIR", pipeline_env / "processed")
    response = client.post("/api/reconstruct/missing-document")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document"]["document_id"] == "missing-document"
    assert body["processing"]["output_path"].endswith("missing-document_document.json")


def test_process_images_uses_layout_document_assets(client, pipeline_env, monkeypatch):
    from app.api import server
    from app.core import config

    document_id = "image-doc"
    processed_dir = pipeline_env / "processed"
    layout_dir = processed_dir / "pymupdf"
    layout_dir.mkdir(parents=True)
    asset_dir = pipeline_env / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "page_0001_image_0001.jpeg").write_bytes(b"fake-image")

    layout_path = layout_dir / f"{document_id}_native_layout.json"
    layout_path.write_text(json.dumps({
        "document_id": document_id,
        "pages": [{
            "page_number": 1,
            "elements": [{
                "element_id": "p0001_e0001_interpreted",
                "type": "figure",
                "bbox": [10, 20, 200, 300],
                "image_path": f"data\\assets\\{document_id}\\page_0001_image_0001.jpeg",
            }],
        }],
    }), encoding="utf-8")

    monkeypatch.setattr(server, "PROJECT_ROOT", pipeline_env)
    monkeypatch.setattr(server, "PROCESSED_DIR", processed_dir)
    monkeypatch.setattr(config.settings, "assets_dir", pipeline_env / "assets")
    monkeypatch.setattr("app.vision.extract_images.describe_image", lambda _png, _prompt: json.dumps({
        "kind": "photo",
        "description": "A test image",
        "key_data": "visible text",
    }))

    response = client.post("/api/process-images", params={
        "layout_relative_path": f"processed/pymupdf/{layout_path.name}",
        "overwrite": "true",
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document_id"] == document_id
    assert body["image_count"] == 1
    assert body["success_count"] == 1

    details_path = processed_dir / "pymupdf" / f"{document_id}_image_details.json"
    details = json.loads(details_path.read_text(encoding="utf-8"))
    assert details["images"][0]["resolved_path"].endswith("page_0001_image_0001.jpeg")


def test_upload_rejects_non_pdf_and_oversize(client, monkeypatch):
    assert client.post("/api/process/pymupdf", files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 400
    from app.core import config
    monkeypatch.setattr(config.settings, "max_upload_mb", 0)
    assert client.post("/api/process/pymupdf", files={"file": ("a.pdf", b"%PDF-1.4 data", "application/pdf")}).status_code == 413
