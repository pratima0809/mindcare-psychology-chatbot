"""Persistent ChromaDB vector store with local sentence-transformers embeddings."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import chromadb
from sentence_transformers import SentenceTransformer

from app.config import settings
from ingestion.chunker import chunk_text


@dataclass
class RetrievedChunk:
    """A single chunk returned from vector similarity search."""

    text: str
    source: str
    category: str
    score: float
    chunk_index: int
    document_id: str


@lru_cache(maxsize=2)
def get_embedding_model(model_name: str = settings.embedding_model) -> SentenceTransformer:
    """Load and cache the local SentenceTransformer model once per process."""
    try:
        return SentenceTransformer(model_name, local_files_only=True)
    except Exception:
        return SentenceTransformer(model_name)


class VectorStore:
    """Wrapper around a persistent ChromaDB collection using cosine similarity."""

    def __init__(self) -> None:
        settings.ensure_directories()
        self.client = chromadb.PersistentClient(path=str(settings.chroma_persist_dir))
        self.collection_name = settings.chroma_collection_name
        self.collection = self._get_or_create_collection()

    def _get_or_create_collection(self):
        # Why cosine space: ChromaDB defaults to L2 distance. Configuring cosine
        # space lets us convert distance -> cosine similarity via (1 - distance),
        # yielding an intuitive [0.0, 1.0] score for threshold comparison.
        return self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        model = get_embedding_model()
        vectors = model.encode(texts, normalize_embeddings=True)
        return vectors.tolist()

    def index_document(
        self,
        doc_id: int | str,
        source_name: str,
        category: str,
        text: str,
    ) -> int:
        """Chunk a document, embed each chunk, and upsert into ChromaDB.

        Every chunk stores both `source` and `category` (along with `document_id`
        and `chunk_index`) in metadata so retrieval stays category-traceable.
        """
        chunks = chunk_text(text)
        if not chunks:
            return 0

        doc_id_str = str(doc_id)
        # Remove stale chunks if re-indexing the same document ID.
        self.delete_document_chunks(doc_id_str)

        ids = [f"doc_{doc_id_str}_chunk_{i}" for i in range(len(chunks))]
        metadatas: list[dict[str, Any]] = [
            {
                "document_id": doc_id_str,
                "source": source_name,
                "category": category,
                "chunk_index": i,
            }
            for i in range(len(chunks))
        ]
        embeddings = self._embed(chunks)

        self.collection.add(
            ids=ids,
            documents=chunks,
            embeddings=embeddings,
            metadatas=metadatas,
        )
        return len(chunks)

    def delete_document_chunks(self, doc_id: int | str) -> None:
        """Delete all chunks belonging to a specific document ID."""
        self.collection.delete(where={"document_id": str(doc_id)})

    def rename_category(self, old_category: str, new_category: str) -> int:
        """Update category metadata on all indexed chunks matching `old_category`."""
        existing = self.collection.get(
            where={"category": old_category},
            include=["metadatas"],
        )
        ids = existing.get("ids") or []
        metadatas = existing.get("metadatas") or []
        if not ids:
            return 0

        updated_metadatas = []
        for meta in metadatas:
            new_meta = dict(meta)
            new_meta["category"] = new_category
            updated_metadatas.append(new_meta)

        self.collection.update(ids=ids, metadatas=updated_metadatas)
        return len(ids)

    def reset_collection(self) -> None:
        """Drop and recreate the ChromaDB collection (used during full Re-index)."""
        try:
            self.client.delete_collection(name=self.collection_name)
        except Exception:
            pass
        self.collection = self._get_or_create_collection()

    def count(self) -> int:
        """Return total number of indexed chunks."""
        return self.collection.count()

    def query(self, query_text: str, top_k: int = settings.top_k_results) -> list[RetrievedChunk]:
        """Embed the query and search across ALL categories, returning top_k chunks."""
        total = self.collection.count()
        if total == 0 or not query_text.strip():
            return []

        n_results = min(top_k, total)
        query_embedding = self._embed([query_text])[0]
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )

        docs = (results.get("documents") or [[]])[0]
        metas = (results.get("metadatas") or [[]])[0]
        dists = (results.get("distances") or [[]])[0]

        chunks: list[RetrievedChunk] = []
        for doc_text, meta, dist in zip(docs, metas, dists):
            # Cosine distance = 1 - cosine_similarity -> similarity = 1 - distance.
            similarity = max(0.0, min(1.0, 1.0 - float(dist)))
            chunks.append(
                RetrievedChunk(
                    text=doc_text,
                    source=str(meta.get("source", "Unknown")),
                    category=str(meta.get("category", "Uncategorized")),
                    score=round(similarity, 4),
                    chunk_index=int(meta.get("chunk_index", 0)),
                    document_id=str(meta.get("document_id", "")),
                )
            )

        chunks.sort(key=lambda c: c.score, reverse=True)
        return chunks


vector_store = VectorStore()
