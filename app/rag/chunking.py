"""Text chunking helpers for RAG embed."""
from __future__ import annotations


def chunk_text(text: str, chunk_size: int = 512, overlap: int = 64) -> list[str]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    size = max(64, chunk_size)
    ov = max(0, min(overlap, size // 2))
    chunks: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(n, start + size)
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(start + 1, end - ov)
    return chunks or [cleaned[:size]]
