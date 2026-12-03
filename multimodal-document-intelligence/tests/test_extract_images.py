import json

from app.core import config
from app.vision import extract_images


def write_layout(path, document_id, elements):
    path.write_text(json.dumps({
        "document_id": document_id,
        "pages": [{"page_number": 1, "elements": elements}],
    }, indent=2), encoding="utf-8")


def test_processes_multiple_images_sequentially_and_saves_one_json(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    document_id = "doc-one"
    asset_dir = tmp_path / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "one.png").write_bytes(b"one")
    (asset_dir / "two.png").write_bytes(b"two")

    layout_path = tmp_path / "layout.json"
    elements = [
        {"type": "section_heading", "element_id": "h1", "text": "Results", "bbox": [0, 10, 100, 20]},
        {"type": "image", "element_id": "img-1", "image_path": "data/assets/doc-one/one.png", "bbox": [10, 30, 90, 100]},
        {"type": "figure_caption", "element_id": "cap-1", "text": "Figure 1. Accuracy chart", "bbox": [10, 102, 90, 112]},
        {"type": "text", "element_id": "text-1", "text": "The values increase over time.", "bbox": [10, 120, 90, 140]},
        {"type": "figure", "element_id": "img-2", "image_path": str(asset_dir / "two.png"), "bbox": [10, 150, 90, 220]},
    ]
    write_layout(layout_path, document_id, elements)

    calls = []

    def fake_describe(image_bytes, prompt):
        calls.append((image_bytes, prompt))
        name = image_bytes.decode()
        return json.dumps({"kind": "chart", "description": name, "key_data": "value"})

    monkeypatch.setattr(extract_images, "describe_image", fake_describe)

    output_path = tmp_path / "image_details.json"
    payload = extract_images.extract_images(layout_path, output_path)

    assert [call[0] for call in calls] == [b"one", b"two"]
    assert "Figure 1. Accuracy chart" in calls[0][1]
    assert "The values increase over time." in calls[0][1]

    assert len(payload["images"]) == 2
    assert payload["results"] == payload["images"]
    assert payload["images"][0]["status"] == "success"
    assert payload["images"][1]["status"] == "success"
    assert json.loads(output_path.read_text(encoding="utf-8"))["images"] == payload["images"]


def test_caption_and_nearby_context_are_passed_to_model(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    document_id = "doc-caption"
    asset_dir = tmp_path / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "chart.png").write_bytes(b"chart")

    layout_path = tmp_path / "layout.json"
    elements = [
        {"type": "text", "element_id": "before", "text": "Model comparison section", "bbox": [0, 0, 100, 10]},
        {"type": "figure", "element_id": "chart", "image_path": "chart.png", "caption_element_id": "cap", "bbox": [10, 20, 90, 100]},
        {"type": "figure_caption", "element_id": "cap", "text": "Figure 2. Model accuracy", "bbox": [10, 102, 90, 112]},
        {"type": "text", "element_id": "after", "text": "Accuracy improved by 8 percent.", "bbox": [10, 120, 90, 140]},
    ]
    write_layout(layout_path, document_id, elements)

    prompts = []

    def fake_describe(image_bytes, prompt):
        prompts.append(prompt)
        return '{"kind":"chart","description":"Accuracy bars","key_data":"8 percent"}'

    monkeypatch.setattr(extract_images, "describe_image", fake_describe)
    payload = extract_images.extract_images(layout_path, tmp_path / "details.json")

    result = payload["images"][0]
    assert result["caption"] == "Figure 2. Model accuracy"
    assert "Model comparison section" in result["nearby_text"]
    assert "Accuracy improved by 8 percent." in result["nearby_text"]
    assert "Caption: Figure 2. Model accuracy" in prompts[0]
    assert "Model comparison section" in prompts[0]


def test_resume_and_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    document_id = "doc-resume"
    asset_dir = tmp_path / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "image.png").write_bytes(b"image")

    layout_path = tmp_path / "layout.json"
    write_layout(layout_path, document_id, [{
        "type": "image",
        "element_id": "image-1",
        "image_path": "image.png",
        "bbox": [1, 2, 3, 4],
    }])

    calls = []

    def fake_describe(image_bytes, prompt):
        calls.append(prompt)
        return '{"kind":"photo","description":"First description","key_data":""}'

    monkeypatch.setattr(extract_images, "describe_image", fake_describe)
    output_path = tmp_path / "details.json"
    first = extract_images.extract_images(layout_path, output_path)

    monkeypatch.setattr(extract_images, "describe_image", lambda _bytes, _prompt: (_ for _ in ()).throw(AssertionError("should reuse success")))
    resumed = extract_images.extract_images(layout_path, output_path)

    assert len(calls) == 1
    assert resumed["images"] == first["images"]

    def overwrite_describe(image_bytes, prompt):
        calls.append(prompt)
        return '{"kind":"photo","description":"Second description","key_data":""}'

    monkeypatch.setattr(extract_images, "describe_image", overwrite_describe)
    overwritten = extract_images.extract_images(layout_path, output_path, overwrite=True)

    assert len(calls) == 2
    assert overwritten["images"][0]["description"] == "Second description"


def test_failure_continues_and_missing_path_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    document_id = "doc-errors"
    asset_dir = tmp_path / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "good.png").write_bytes(b"good")

    layout_path = tmp_path / "layout.json"
    write_layout(layout_path, document_id, [
        {"type": "figure", "element_id": "bad", "image_path": "bad.png", "bbox": [0, 0, 10, 10]},
        {"type": "figure", "element_id": "fail", "image_path": "good.png", "bbox": [0, 20, 10, 30]},
        {"type": "image", "element_id": "missing", "image_path": "missing.png", "bbox": [0, 40, 10, 50]},
    ])

    def fake_describe(image_bytes, prompt):
        if image_bytes == b"good":
            raise RuntimeError("vision unavailable")
        return '{"kind":"photo","description":"ok","key_data":""}'

    monkeypatch.setattr(extract_images, "describe_image", fake_describe)
    output_path = tmp_path / "details.json"
    payload = extract_images.extract_images(layout_path, output_path)

    assert [item["status"] for item in payload["images"]] == ["skipped", "error", "skipped"]
    assert payload["images"][0]["error"]
    assert payload["images"][1]["error"] == "vision unavailable"
    assert payload["images"][2]["error"]

    saved = json.loads(output_path.read_text(encoding="utf-8"))
    assert len(saved["images"]) == 3


def test_failed_image_does_not_stop_next_success(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "assets_dir", tmp_path / "assets")
    document_id = "doc-failure"
    asset_dir = tmp_path / "assets" / document_id
    asset_dir.mkdir(parents=True)
    (asset_dir / "first.png").write_bytes(b"first")
    (asset_dir / "second.png").write_bytes(b"second")

    layout_path = tmp_path / "layout.json"
    write_layout(layout_path, document_id, [
        {"type": "figure", "element_id": "first", "image_path": "first.png", "bbox": [0, 0, 10, 10]},
        {"type": "figure", "element_id": "second", "image_path": "second.png", "bbox": [0, 20, 10, 30]},
    ])

    calls = []

    def fake_describe(image_bytes, prompt):
        calls.append(image_bytes)
        if image_bytes == b"first":
            raise RuntimeError("first failed")
        return '{"kind":"diagram","description":"second succeeded","key_data":""}'

    monkeypatch.setattr(extract_images, "describe_image", fake_describe)
    payload = extract_images.extract_images(layout_path, tmp_path / "details.json")

    assert calls == [b"first", b"second"]
    assert payload["images"][0]["status"] == "error"
    assert payload["images"][1]["status"] == "success"


def test_overwrite_parser_option():
    parser = extract_images.build_parser()
    args = parser.parse_args(["layout.json", "--overwrite", "--output", "details.json"])
    assert args.layout == "layout.json"
    assert args.overwrite is True
    assert args.output == "details.json"
