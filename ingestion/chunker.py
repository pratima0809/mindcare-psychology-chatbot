"""Token-based text chunking using the embedding model's HuggingFace tokenizer.

Why ~500 tokens with ~50-token overlap:
- 500 tokens keeps each retrieved chunk rich enough to hold a complete coping
  strategy or explanation for the LLM, rather than fragmented sentences.
- 50 tokens of overlap prevents ideas that cross a chunk boundary from losing
  context during retrieval.
- Using all-MiniLM-L6-v2's own tokenizer avoids extra dependencies like
  tiktoken while staying consistent with the embedding model's vocabulary.
  (Note: all-MiniLM-L6-v2 embeds up to 256 wordpiece tokens per vector, while
  the full ~500-token chunk text is stored and passed to the answering LLM.)
"""

from __future__ import annotations

from functools import lru_cache

from transformers import AutoTokenizer

from app.config import settings


@lru_cache(maxsize=2)
def get_tokenizer(model_name: str = settings.embedding_model):
    """Load and cache the HuggingFace tokenizer for the embedding model."""
    repo_id = (
        model_name
        if "/" in model_name
        else f"sentence-transformers/{model_name}"
    )
    try:
        return AutoTokenizer.from_pretrained(repo_id, local_files_only=True)
    except Exception:
        return AutoTokenizer.from_pretrained(repo_id)


def chunk_text(
    text: str,
    chunk_size: int = settings.chunk_size_tokens,
    chunk_overlap: int = settings.chunk_overlap_tokens,
    model_name: str = settings.embedding_model,
) -> list[str]:
    """Split text into overlapping token windows of approximately `chunk_size` tokens."""
    if not text or not text.strip():
        return []
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be >= 0 and < chunk_size")

    tokenizer = get_tokenizer(model_name)
    # Encode without model special tokens ([CLS]/[SEP]) or truncation warnings.
    token_ids: list[int] = tokenizer.encode(
        text,
        add_special_tokens=False,
        truncation=False,
    )

    if len(token_ids) <= chunk_size:
        return [text.strip()]

    step = chunk_size - chunk_overlap
    chunks: list[str] = []
    for start in range(0, len(token_ids), step):
        window = token_ids[start : start + chunk_size]
        if not window:
            break
        decoded = tokenizer.decode(window, skip_special_tokens=True).strip()
        if decoded:
            chunks.append(decoded)
        if start + chunk_size >= len(token_ids):
            break

    return chunks
