"""Page-by-page PDF extraction with source & page metadata (PyMuPDF)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Iterable, List, Union

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24 preferred import name
except ImportError:  # older PyMuPDF
    import fitz
from langchain_core.documents import Document

logger = logging.getLogger("satyasetu.ingestion.pdf_loader")

PathLike = Union[str, Path]


def _clean_text(text: str) -> str:
    text = text.replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def load_pdf(path: PathLike, source_name: str | None = None) -> List[Document]:
    """Extract one `Document` per non-empty page.

    Metadata: `source` (file name), `page` (1-based), `total_pages`, `file_path`.
    """
    path = Path(path)
    source = source_name or path.name
    documents: List[Document] = []
    with fitz.open(path) as pdf:
        total = pdf.page_count
        for index in range(total):
            text = _clean_text(pdf.load_page(index).get_text("text"))
            if not text:
                continue
            documents.append(
                Document(
                    page_content=text,
                    metadata={
                        "source": source,
                        "page": index + 1,
                        "total_pages": total,
                        "file_path": str(path),
                    },
                )
            )
    logger.info("Loaded %s: %d non-empty page(s)", source, len(documents))
    return documents


def load_pdfs(paths: Iterable[PathLike]) -> List[Document]:
    docs: List[Document] = []
    for p in paths:
        try:
            docs.extend(load_pdf(p))
        except Exception as exc:  # corrupt/encrypted PDFs should not kill ingestion
            logger.error("Failed to read %s: %s", p, exc)
    return docs


def load_directory(directory: PathLike) -> List[Document]:
    directory = Path(directory)
    if not directory.exists():
        logger.warning("PDF directory %s does not exist", directory)
        return []
    return load_pdfs(sorted(directory.glob("*.pdf")))
