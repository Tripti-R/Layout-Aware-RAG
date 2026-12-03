"""Discover existing reconstruction sources without rerunning extraction."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT, resolve_path, settings


class SourceDiscovery:
    def __init__(self, document_id: str, processing_dir: str | Path):
        self.document_id = document_id
        self.processing_dir = Path(processing_dir)
        if not self.processing_dir.is_absolute():
            self.processing_dir = PROJECT_ROOT / self.processing_dir
        self.processing_dir = self.processing_dir.resolve()

    def _find(self, patterns: list[str]) -> list[Path]:
        found: list[Path] = []
        for pattern in patterns:
            found.extend(self.processing_dir.rglob(pattern))
        unique = sorted(set(found), key=lambda path: str(path).lower())
        return [path for path in unique if path.is_file()]

    def discover(self) -> dict[str, Any]:
        stem = self.document_id.split("_")[0]
        tail = self.document_id

        candidates = {
            "native_layout": self._find([
                f"**/{tail}_native_layout.json",
                f"**/*{stem}*native_layout.json",
                f"**/{tail}_native_layout_semantic.json",
            ]),
            "native": self._find([
                f"**/{tail}_native.json",
                f"**/*{stem}*native.json",
            ]),
            "vision": self._find([
                f"**/{tail}_image_details.json",
                f"**/*{stem}*image_details.json",
            ]),
            "docling": self._find([
                f"**/*{stem}*_docling.json",
            ]),
            "unstructured": self._find([
                f"**/*{stem}*_unstructured.json",
            ]),
            "semantic": self._find([
                f"**/{tail}_native_layout_semantic.json",
                f"**/*{stem}*native_layout_semantic.json",
            ]),
            "validation": self._find([
                f"**/{tail}_native_layout_semantic_validation.json",
                f"**/*{stem}*native_layout_semantic_validation.json",
            ]),
            "marker": self._find([
                f"**/*{stem}*/**/*_meta.json",
                f"**/*{stem}*_meta.json",
            ]),
        }

        # Resolve layout first, then use its real source filename to find
        # tool-specific IDs that do not share the PyMuPDF document ID.
        layout_candidates = candidates["native_layout"]
        layout_path = next((path for path in layout_candidates if "_native_layout.json" in path.name), None)
        source_name = ""
        if layout_path:
            try:
                layout_data = json.loads(layout_path.read_text(encoding="utf-8"))
                source_name = str(layout_data.get("source", {}).get("filename") or "")
                source_stem = Path(source_name).stem
                if source_stem:
                    underscore_parts = [part for part in source_stem.split("_") if part]
                    searchable_name = next(
                        (part for part in underscore_parts if "-" in part),
                        source_stem,
                    )
                    candidates["docling"].extend(self._find([f"**/*{searchable_name}*_docling.json"]))
                    candidates["unstructured"].extend(self._find([f"**/*{searchable_name}*_unstructured.json"]))
                    candidates["marker"].extend(self._find([f"**/*{searchable_name}*/*_meta.json", f"**/*{searchable_name}*_meta.json"]))
            except (OSError, json.JSONDecodeError):
                pass

        candidates["docling"] = sorted(set(candidates["docling"]), key=lambda p: str(p).lower())
        candidates["unstructured"] = sorted(set(candidates["unstructured"]), key=lambda p: str(p).lower())
        candidates["marker"] = sorted(set(candidates["marker"]), key=lambda p: str(p).lower())

        # Vision files carry layout_path, which is the strongest cross-tool match.
        vision_matches: list[Path] = []
        if layout_path:
            for vision_path in self._find(["**/*_image_details.json"]):
                try:
                    vision_data = json.loads(vision_path.read_text(encoding="utf-8"))
                    vision_layout = str(vision_data.get("layout_path") or "")
                    source_stem = Path(source_name).stem if source_name else ""
                    underscore_parts = [part for part in source_stem.split("_") if part]
                    searchable_name = next((part for part in underscore_parts if "-" in part), source_stem)
                    if (layout_path.name in vision_layout
                        or source_name and source_name in vision_layout
                        or searchable_name and searchable_name.lower() in vision_layout.lower()
                        or searchable_name and searchable_name.lower() in str(vision_path).lower()):
                        vision_matches.append(vision_path)
                except (OSError, json.JSONDecodeError):
                    continue
        if vision_matches:
            candidates["vision"] = vision_matches

        sources: dict[str, Any] = {"available": {}, "missing": [], "warnings": []}
        priority = {
            "native_layout": "layout",
            "native": "native",
            "vision": "vision",
            "docling": "docling",
            "unstructured": "unstructured",
            "semantic": "semantic",
            "validation": "validation",
            "marker": "marker",
        }

        for key, paths in candidates.items():
            if not paths:
                sources["missing"].append(key)
                continue
            path = paths[0]
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                sources["available"][priority[key]] = {
                    "path": str(path.resolve()),
                    "data": data,
                }
            except (OSError, json.JSONDecodeError) as exc:
                sources["missing"].append(key)
                sources["warnings"].append({
                    "type": "source_load_error",
                    "source": key,
                    "path": str(path),
                    "message": str(exc),
                })

        if "layout" not in sources["available"]:
            sources["warnings"].append({
                "type": "missing_primary_source",
                "source": "layout",
                "message": "Native layout JSON is unavailable; reconstruction will use fallback sources.",
            })

        return sources
