"""Text extraction utilities for PDF, HTML, and TXT documents."""

from __future__ import annotations

import re
from pathlib import Path

from bs4 import BeautifulSoup
from pypdf import PdfReader

SUPPORTED_EXTENSIONS = {".pdf", ".html", ".htm", ".txt"}


def _clean_text(text: str) -> str:
    """Normalize line endings and excessive whitespace while keeping paragraphs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse runs of spaces/tabs on a line.
    text = re.sub(r"[ \t]+", " ", text)
    # Collapse 3+ newlines into a clean paragraph break.
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text_from_pdf(file_path: Path) -> str:
    """Extract text page-by-page from a PDF file."""
    reader = PdfReader(str(file_path))
    pages: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            pages.append(page_text)
    return _clean_text("\n\n".join(pages))


def extract_text_from_html(file_path: Path) -> str:
    """Extract readable body text from an HTML file, stripping scripts/styles."""
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    return _clean_text(text)


def extract_text_from_txt(file_path: Path) -> str:
    """Read plain text from a .txt file with UTF-8/latin-1 fallback."""
    try:
        raw = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raw = file_path.read_text(encoding="latin-1", errors="replace")
    return _clean_text(raw)


def extract_text(file_path: Path) -> str:
    """Dispatch extraction by file extension and validate non-empty content."""
    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '{suffix}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}"
        )

    if suffix == ".pdf":
        text = extract_text_from_pdf(file_path)
    elif suffix in {".html", ".htm"}:
        text = extract_text_from_html(file_path)
    else:
        text = extract_text_from_txt(file_path)

    if not text:
        raise ValueError(f"No readable text could be extracted from '{file_path.name}'.")
    return text
