"""CLI script to index category-tagged documents into ChromaDB and test retrieval.

Expected folder layout when indexing from disk:
    data/documents/
        Heartbreak _ relationship breakup/   (or slug/category folder name)
            guide.pdf
        Grief and loss/
            coping.txt
        ...

Usage examples:
    python -m ingestion.index_documents --reset
    python -m ingestion.index_documents --query "How do I cope after a breakup?"
    python -m ingestion.index_documents --file path/to/doc.pdf --category "Grief and loss"
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from app.config import DEFAULT_CATEGORIES, settings
from ingestion.extractors import SUPPORTED_EXTENSIONS, extract_text
from ingestion.vector_store import vector_store

# Map safe filesystem folder names back to canonical category names when needed.
FOLDER_TO_CATEGORY: dict[str, str] = {
    cat.lower().replace("/", "_"): cat for cat in DEFAULT_CATEGORIES
}


def resolve_category_name(folder_name: str) -> str:
    """Resolve a folder name under data/documents/ to a canonical category label."""
    key = folder_name.strip().lower()
    if key in FOLDER_TO_CATEGORY:
        return FOLDER_TO_CATEGORY[key]
    for cat in DEFAULT_CATEGORIES:
        if cat.lower() == key:
            return cat
    return folder_name.strip()


def deterministic_doc_id(file_path: Path, category: str) -> str:
    """Generate a stable ID for CLI-indexed files so re-runs overwrite cleanly."""
    digest = hashlib.sha1(f"{category}:{file_path.name}".encode("utf-8")).hexdigest()
    return f"cli_{digest[:12]}"


def index_directory(docs_dir: Path, reset: bool = False) -> int:
    """Index all supported files in category subdirectories under `docs_dir`."""
    if reset:
        vector_store.reset_collection()

    if not docs_dir.exists():
        print(f"Directory does not exist: {docs_dir}")
        return 0

    total_chunks = 0
    for category_dir in sorted(docs_dir.iterdir()):
        if not category_dir.is_dir():
            continue
        category = resolve_category_name(category_dir.name)
        for file_path in sorted(category_dir.iterdir()):
            if not file_path.is_file():
                continue
            if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            text = extract_text(file_path)
            doc_id = deterministic_doc_id(file_path, category)
            chunks = vector_store.index_document(
                doc_id=doc_id,
                source_name=file_path.name,
                category=category,
                text=text,
            )
            total_chunks += chunks
            print(f"Indexed '{file_path.name}' -> [{category}] ({chunks} chunks)")

    print(f"Done. Total chunks in ChromaDB: {vector_store.count()}")
    return total_chunks


def run_query(query_text: str, top_k: int = settings.top_k_results) -> None:
    """Execute a retrieval query across all categories and display results."""
    results = vector_store.query(query_text, top_k=top_k)
    print(f"\nQuery: {query_text}")
    print(f"Threshold: {settings.similarity_threshold} | Chunks in store: {vector_store.count()}")
    print("-" * 72)
    if not results:
        print("No chunks found in vector store.")
        return
    for i, chunk in enumerate(results, start=1):
        status = "PASS" if chunk.score >= settings.similarity_threshold else "BELOW"
        preview = chunk.text[:180].replace("\n", " ")
        print(
            f"{i}. [{status}] score={chunk.score:.4f} | category='{chunk.category}' "
            f"| source='{chunk.source}' (chunk {chunk.chunk_index})"
        )
        print(f"   {preview}...")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Index psychology help documents into ChromaDB and test retrieval."
    )
    parser.add_argument(
        "--index-dir",
        type=Path,
        default=settings.documents_dir,
        help="Root directory with category subfolders (default: data/documents)",
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="Index a single file instead of scanning --index-dir",
    )
    parser.add_argument(
        "--category",
        type=str,
        help="Category name when indexing a single --file",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset the ChromaDB collection before indexing",
    )
    parser.add_argument(
        "--query",
        type=str,
        help="Test retrieval with a query string",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=settings.top_k_results,
        help="Number of chunks to retrieve for --query",
    )
    args = parser.parse_args()

    if args.file:
        if not args.category:
            parser.error("--category is required when using --file")
        if args.reset:
            vector_store.reset_collection()
        text = extract_text(args.file)
        doc_id = deterministic_doc_id(args.file, args.category)
        chunks = vector_store.index_document(
            doc_id=doc_id,
            source_name=args.file.name,
            category=args.category,
            text=text,
        )
        print(f"Indexed '{args.file.name}' -> [{args.category}] ({chunks} chunks)")
    elif not args.query or args.reset:
        index_directory(args.index_dir, reset=args.reset)

    if args.query:
        run_query(args.query, top_k=args.top_k)


if __name__ == "__main__":
    main()
