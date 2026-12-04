from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def resolve_path(path: Path) -> Path:
    """Resolve a settings path against the project root (absolute paths pass through)."""
    path = Path(path)
    return path if path.is_absolute() else PROJECT_ROOT / path


class Settings(BaseSettings):
    project_name: str = "Multimodal Document Intelligence"
    environment: str = "development"
    debug: bool = True

    # Storage
    data_dir: Path = Path("data")
    originals_dir: Path = Path("data/originals")
    processed_dir: Path = Path("data/processed")
    page_images_dir: Path = Path("data/page_images")
    assets_dir: Path = Path("data/assets")
    logs_dir: Path = Path("data/logs")
    unified_dir: Path = Path("data/unified")
    vectors_dir: Path = Path("data/vectors")

    # Extraction
    pdf_render_dpi: int = 200
    ocr_min_chars: int = 20          # pages with less native text than this are OCR'd
    ocr_language: str = "eng"
    max_upload_mb: int = 50

    # Ollama
    ollama_url: str = "http://localhost:11434"
    embedding_model: str = "nomic-embed-text"
    # nomic-embed-text expects these prefixes. Set both to "" for models that do not.
    embedding_doc_prefix: str = "search_document: "
    embedding_query_prefix: str = "search_query: "
    vision_model: str = "nemotron-3.5-bolt:e4b"
    enable_vlm: bool = True          # describe figures with the vision model
    vlm_min_figure_pt: float = 40.0  # ignore figures smaller than this (points)

    # Chunking
    chunk_max_chars: int = 1200
    chunk_overlap_chars: int = 120

    # API
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
