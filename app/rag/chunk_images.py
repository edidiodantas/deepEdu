"""Imagens ligadas a um trecho do acervo (Padrão IPEIA, PAD-03 e PAD-06).

O Chroma só guarda metadados simples (texto, número, booleano), por isso as listas de
imagens do pacote do Indexador ficam gravadas como JSON. Aqui elas são lidas de volta,
na ordem em que a resposta as mostra: figuras/tabelas, fórmulas e, por fim, a página.
"""

from __future__ import annotations

import json
from pathlib import Path

IMAGE_FIELDS = (
    ("figure_files", "figura"),
    ("formula_image_files", "fórmula"),
    ("image_files", "página"),
)
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}


def decode_list(value) -> list:
    """Lista gravada como JSON no Chroma (ou já lista, em testes)."""
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


def chunk_images(metadata: dict | None) -> list[dict]:
    """[{"path", "kind"}] sem repetir caminho; fórmulas vazias (None) ficam de fora."""
    meta = metadata or {}
    seen: set[str] = set()
    images: list[dict] = []
    for field, kind in IMAGE_FIELDS:
        for path in decode_list(meta.get(field)):
            if not path or path in seen:
                continue
            seen.add(path)
            images.append({"path": str(path), "kind": kind})
    return images


def image_file(metadata: dict | None, index: int) -> Path | None:
    """Arquivo da imagem `index` do trecho, se existir e for imagem; senão None."""
    images = chunk_images(metadata)
    if not 0 <= index < len(images):
        return None
    path = Path(images[index]["path"])
    if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
        return None
    return path


def stored_chunk_metadata(chunk_id: str) -> dict | None:
    """Metadados do trecho gravado no Chroma (sem carregar o modelo de embedding)."""
    import chromadb

    from app.core.config import settings
    from app.rag.constants import COLLECTION_NAME

    try:
        client = chromadb.PersistentClient(path=settings.CHROMA_DIR)
        collection = client.get_collection(COLLECTION_NAME)
        found = collection.get(ids=[chunk_id], include=["metadatas"])
    except Exception:
        return None
    metadatas = found.get("metadatas") or []
    return metadatas[0] if metadatas else None
