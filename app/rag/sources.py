"""Resumo dos trechos do material usados numa resposta.

O texto do trecho é mostrado só ao administrador; as imagens ligadas ao trecho
(figuras, tabelas, fórmulas e a página — Padrão IPEIA, PAD-03) aparecem para todos,
junto da resposta.
"""

import os
from urllib.parse import urlencode

from app.rag.chunk_images import chunk_images, decode_list


def image_url(chunk_id: str, index: int) -> str:
    return "/imagem?" + urlencode({"trecho": chunk_id, "n": index})


def source_summary(docs) -> list[dict]:
    """Trechos usados na resposta, para conferir de onde ela veio e mostrar as imagens."""
    sources = []
    for doc in docs:
        meta = doc.metadata or {}
        path = meta.get("source_file") or meta.get("source") or "?"
        name = meta.get("document_name") or os.path.basename(str(path))
        pages = [int(p) for p in decode_list(meta.get("pages"))]
        page = meta.get("page")
        if not pages and isinstance(page, (int, float)):
            # PyMuPDF/PyPDF numeram a partir de 0; a pessoa lê a partir de 1.
            pages = [int(page) + 1]
        chunk_id = meta.get("chunk_id")
        images = [
            {"url": image_url(chunk_id, i), "kind": img["kind"]}
            for i, img in enumerate(chunk_images(meta))
        ] if chunk_id else []
        snippet = " ".join((doc.page_content or "").split())
        sources.append(
            {
                "file": name,
                "page": pages[0] if pages else None,
                "pages": pages,
                "score": round(float(meta.get("gate_score", meta.get("score", 0.0)) or 0.0), 3),
                "chunk_id": chunk_id,
                "snippet": snippet[:280] + ("…" if len(snippet) > 280 else ""),
                "images": images,
            }
        )
    return sources
