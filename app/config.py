"""Centralized configuration loaded from environment variables (.env).

Default runtime settings (similarity threshold, fallback toggle, system prompt,
and helpline text) are also stored in SQLite once the database is initialized so
admins can adjust them at runtime from the admin panel.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Resolve project root regardless of which subdirectory a CLI script runs from.
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEFAULT_CATEGORIES: list[str] = [
    "Heartbreak / relationship breakup",
    "Grief and loss",
    "Academic / exam pressure",
    "Loneliness and isolation",
]

DEFAULT_SYSTEM_PROMPT = (
    "You are a compassionate, supportive psychology assistant. "
    "Always be warm and acknowledge the user's feelings first before offering "
    "practical, constructive guidance.\n"
    "Safety and accuracy rules:\n"
    "- Never diagnose any mental health condition.\n"
    "- Never recommend or mention specific medications or dosages.\n"
    "- Always remind the user that this conversation is not a substitute for a "
    "qualified mental health professional, and encourage professional support "
    "when appropriate.\n"
    "- In document-grounded mode, answer ONLY using the provided context. If the "
    "context does not answer the question, clearly say so instead of guessing.\n"
    "- Never invent facts, statistics, or sources."
)

# Marked placeholder: the project owner must supply verified helpline numbers.
DEFAULT_HELPLINE_TEXT = (
    "[PLACEHOLDER - INSERT VERIFIED CRISIS HELPLINE NUMBERS AND RESOURCES HERE]"
)


def _resolve_path(raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else (BASE_DIR / path).resolve()


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    base_dir: Path = BASE_DIR

    # LLM settings
    llm_provider: str = os.getenv("LLM_PROVIDER", "anthropic")
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

    # Embeddings & vector store
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    chroma_persist_dir: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("CHROMA_PERSIST_DIR", "./data/chroma")
        )
    )
    chroma_collection_name: str = os.getenv(
        "CHROMA_COLLECTION_NAME", "psychology_docs"
    )
    documents_dir: Path = field(
        default_factory=lambda: _resolve_path(
            os.getenv("DOCUMENTS_DIR", "./data/documents")
        )
    )

    # Chunking
    # ~500 tokens keeps each chunk focused on one coherent concept/section,
    # while ~50 tokens of overlap prevents sentences/ideas at boundaries from
    # losing context during retrieval.
    chunk_size_tokens: int = int(os.getenv("CHUNK_SIZE_TOKENS", "500"))
    chunk_overlap_tokens: int = int(os.getenv("CHUNK_OVERLAP_TOKENS", "50"))

    # Retrieval & safety defaults
    # Why a threshold matters: vector search always returns top-k results even
    # for completely unrelated queries. Requiring cosine similarity >= threshold
    # avoids forcing the LLM to hallucinate from irrelevant passages.
    similarity_threshold: float = float(os.getenv("SIMILARITY_THRESHOLD", "0.35"))
    top_k_results: int = int(os.getenv("TOP_K_RESULTS", "4"))
    fallback_enabled: bool = _parse_bool(os.getenv("FALLBACK_ENABLED"), True)
    helpline_text: str = os.getenv("HELPLINE_TEXT", DEFAULT_HELPLINE_TEXT)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT

    # Database & admin auth
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./data/app.db")
    jwt_secret_key: str = os.getenv(
        "JWT_SECRET_KEY", "change-me-to-a-long-random-secret-key"
    )
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))
    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "change-me-strong-password")

    def ensure_directories(self) -> None:
        """Create required data directories if they do not exist."""
        self.chroma_persist_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()

if __name__ == "__main__":
    settings.ensure_directories()
    print(f"Base dir:       {settings.base_dir}")
    print(f"Documents dir:  {settings.documents_dir}")
    print(f"Chroma dir:     {settings.chroma_persist_dir}")
    print(f"LLM provider:   {settings.llm_provider} ({settings.anthropic_model})")
    print(f"Embedding:      {settings.embedding_model}")
    print(f"Chunking:       {settings.chunk_size_tokens} tokens (overlap {settings.chunk_overlap_tokens})")
    print(f"Threshold:      {settings.similarity_threshold} (top_k={settings.top_k_results})")
    print(f"Categories:     {DEFAULT_CATEGORIES}")
