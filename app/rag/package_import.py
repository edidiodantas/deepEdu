"""Importador do pacote do Indexador IPEIA (Padrão IPEIA, PAD-04, PAD-05 e PAD-06).

Lê o JSONL que o Indexador grava em ~/IPEIA/01_DeepEdu/para_importar/deepedu_materials.jsonl
(uma linha por trecho: `id`, `text`, `metadata`; imagens em deepedu_materials_arquivos/,
com caminhos relativos ao JSONL) e grava os trechos no Chroma **como estão**,
sem recortar de novo (o recorte partiria o marcador [FÓRMULA …] e separaria o texto das
imagens). O id do trecho é o id no Chroma: importar o mesmo pacote de novo substitui os
trechos (upsert) em vez de duplicar.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import settings
from app.rag.constants import COLLECTION_NAME
from app.rag.embeddings import (
    INDEX_MODEL_KEY,
    IndexModelMismatch,
    collection_metadata,
    count_embedding_tokens,
    make_embeddings,
)

ORIGIN = "indexador_ipeia"
# Limite de entrada do bge-m3: acima disso o fim do trecho seria cortado na busca.
EMBEDDING_MAX_TOKENS = 8192
_LIST_FIELDS = ("image_files", "figure_files", "formula_image_files")


class PackageFormatError(ValueError):
    """Linha do JSONL fora do formato do Indexador."""


@dataclass
class ImportReport:
    path: str
    chunks: int = 0
    documents: int = 0
    images: int = 0
    over_chunk_size: list[str] = field(default_factory=list)  # passam de CHUNK_CHILD_TOKENS
    missing_images: list[str] = field(default_factory=list)


def read_package(path: str | Path) -> list[dict]:
    """Linhas do JSONL, conferidas: id e texto não vazios, metadados como objeto."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Pacote do Indexador não encontrado: {source}")
    rows: list[dict] = []
    seen: set[str] = set()
    with source.open(encoding="utf-8") as fh:
        for number, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise PackageFormatError(f"linha {number}: JSON inválido ({exc.msg})") from exc
            record_id = str(row.get("id") or "").strip()
            text = row.get("text")
            meta = row.get("metadata")
            if not record_id or not isinstance(text, str) or not text.strip():
                raise PackageFormatError(f"linha {number}: trecho sem id ou sem texto")
            if not isinstance(meta, dict):
                raise PackageFormatError(f"linha {number}: metadata ausente ou fora do formato")
            if record_id in seen:
                # O Indexador grava cada id uma vez; se repetir, vale a última linha.
                rows = [r for r in rows if r["id"] != record_id]
            seen.add(record_id)
            rows.append({"id": record_id, "text": text, "metadata": _absolute_paths(meta, source.parent)})
    return rows


def _absolute_paths(meta: dict, base: Path) -> dict:
    """Caminhos de imagem/PDF relativos viram absolutos a partir da pasta do JSONL.

    O Indexador (0.13+) grava caminhos relativos ao JSONL, com os arquivos copiados para
    <coleção>_arquivos/ ao lado dele (pasta portátil). O Chroma guarda o caminho absoluto,
    que é o que a rota /imagem abre. Caminhos já absolutos (Indexador antigo) ficam como estão.
    """

    def fix(value):
        if not isinstance(value, str) or not value:
            return value
        path = Path(value).expanduser()
        return value if path.is_absolute() else str((base / path).resolve())

    out = dict(meta)
    for name in _LIST_FIELDS:
        if isinstance(out.get(name), list):
            out[name] = [fix(v) for v in out[name]]
    out["source_file"] = fix(out.get("source_file"))
    return out


def to_chroma_metadata(record: dict) -> dict:
    """Metadados do trecho no formato do Chroma (só valores simples; listas viram JSON).

    PAD-06: document_name, page_indices, chunk_id, source_file e as listas de imagens.
    """
    meta = record["metadata"]
    pages = [int(p) for p in meta.get("pages") or []]  # o Indexador numera a partir de 1
    if "page_indices" in meta:
        page_indices = [int(p) for p in meta.get("page_indices") or []]
    else:
        page_indices = [p - 1 for p in pages]
    document_name = str(meta.get("document_name") or meta.get("document_key") or "material")
    out: dict = {
        "chunk_id": record["id"],
        "origin": ORIGIN,
        "document_name": document_name,
        "document_id": str(meta.get("document_id") or ""),
        "document_key": str(meta.get("document_key") or ""),
        "artifact_id": str(meta.get("artifact_id") or ""),
        "chunk_index": int(meta.get("chunk_index") or 0),
        "page_indices": json.dumps(page_indices),
        "pages": json.dumps(pages or [p + 1 for p in page_indices]),
        "source_file": str(meta.get("source_file") or ""),
        # "source" é o que o resto do DeepEdu mostra como nome do material.
        "source": document_name,
        "extraction_method": str(meta.get("extraction_method") or "native"),
        "ocr_used": bool(meta.get("ocr_used", False)),
    }
    if page_indices:
        out["page"] = page_indices[0]  # 0-based, como o carregador de PDF
    for name in _LIST_FIELDS:
        values = meta.get(name) or []
        if not isinstance(values, list):
            raise PackageFormatError(f"trecho {record['id']}: {name} deveria ser lista")
        out[name] = json.dumps([str(v) for v in values if v], ensure_ascii=False)
    return out


def _open_collection(recreate: bool):
    """Coleção do acervo, criada com o modelo gravado; recusa misturar modelos (PAD-01)."""
    import chromadb

    Path(settings.CHROMA_DIR).mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=settings.CHROMA_DIR)
    if recreate:
        try:
            client.delete_collection(COLLECTION_NAME)
        except Exception:
            pass
    try:
        # get_or_create_collection(metadata=...) sobrescreveria o registro do modelo antigo.
        collection = client.get_collection(COLLECTION_NAME)
    except Exception:
        collection = client.create_collection(COLLECTION_NAME, metadata=collection_metadata())
    indexed = (collection.metadata or {}).get(INDEX_MODEL_KEY)
    if indexed != settings.EMBEDDING_MODEL:
        if collection.count() == 0:
            # Coleção vazia criada sem o registro do modelo: recria do jeito certo.
            client.delete_collection(COLLECTION_NAME)
            collection = client.create_collection(COLLECTION_NAME, metadata=collection_metadata())
        else:
            raise IndexModelMismatch(
                f"A coleção {COLLECTION_NAME} tem trechos indexados com "
                f"{indexed or 'outro modelo (índice antigo)'}; o DeepEdu usa {settings.EMBEDDING_MODEL}. "
                "Use --recriar para apagar a coleção atual e importar de novo."
            )
    return collection


def import_package(
    path: str | Path | None = None,
    *,
    recreate: bool = False,
    batch_size: int = 32,
    correlation_id: str = "import-indexador",
    embed_documents=None,
) -> ImportReport:
    """Grava os trechos prontos do pacote no Chroma (upsert pelo id), sem recortar."""
    from app.audit.service import log_event
    from app.rag.index_versions import create_version

    source = Path(path or settings.INDEXADOR_JSONL).expanduser()
    rows = read_package(source)
    if not rows:
        raise PackageFormatError(f"Pacote vazio: {source}")

    report = ImportReport(path=str(source), chunks=len(rows))
    metadatas = [to_chroma_metadata(r) for r in rows]
    for row, meta in zip(rows, metadatas):
        tokens = count_embedding_tokens(row["text"])
        if tokens > EMBEDDING_MAX_TOKENS:
            raise PackageFormatError(
                f"trecho {row['id']} tem {tokens} tokens; o bge-m3 aceita {EMBEDDING_MAX_TOKENS}"
            )
        if tokens > settings.CHUNK_CHILD_TOKENS:
            report.over_chunk_size.append(row["id"])
        for name in _LIST_FIELDS:
            for image in json.loads(meta[name]):
                report.images += 1
                if not Path(image).is_file():
                    report.missing_images.append(image)
    report.documents = len({m["document_id"] or m["document_name"] for m in metadatas})

    embed = embed_documents or make_embeddings().embed_documents
    collection = _open_collection(recreate)
    for start in range(0, len(rows), batch_size):
        part = rows[start : start + batch_size]
        collection.upsert(
            ids=[r["id"] for r in part],
            documents=[r["text"] for r in part],
            metadatas=metadatas[start : start + batch_size],
            embeddings=embed([r["text"] for r in part]),
        )

    # Versão da base (art. 17, § 4º, VIII): o manifesto guarda o hash do JSONL importado.
    manifest = create_version(
        settings.CHROMA_DIR,
        source,
        chunks=collection.count(),
        documents=report.documents,
    )
    log_event(
        correlation_id=correlation_id,
        actor_type="system",
        actor_id="importador-indexador",
        session_id="indexer",
        action="index.imported",
        resource=str(source),
        outcome="success",
        metadata={
            "chunks": report.chunks,
            "documents": report.documents,
            "images": report.images,
            "missing_images": len(report.missing_images),
            "over_chunk_size": len(report.over_chunk_size),
            "recreated": recreate,
            "embedding_model": settings.EMBEDDING_MODEL,
            "index_version": manifest["version"],
            "manifest_hash": manifest["manifest_hash"],
        },
        fail_closed=True,
    )
    return report
