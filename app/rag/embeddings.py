"""Modelo de embedding e base vetorial do DeepEdu (Padrão IPEIA, PAD-01 e PAD-02).

- PAD-01: o modelo é BAAI/bge-m3. O nome do modelo fica gravado nos metadados da coleção
  ao indexar, e a busca é recusada se o índice foi gerado com outro modelo (os vetores
  de modelos diferentes não se comparam; com dimensões diferentes, o Chroma nem aceita).
- PAD-02: os trechos são medidos com o tokenizador do próprio bge-m3.

EMBEDDING_MODEL é o nome do modelo (o que vale para a conferência). EMBEDDING_MODEL_PATH,
se preenchido, é uma pasta local com os arquivos do mesmo modelo (sem baixar nada).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.core.config import settings
from app.rag.constants import COLLECTION_NAME

INDEX_MODEL_KEY = "embedding_model"


class IndexModelMismatch(ValueError):
    """A coleção foi indexada com outro modelo de embedding: é preciso reindexar."""


def embedding_source() -> str:
    """Pasta local do modelo, se existir; senão o nome no Hugging Face."""
    local = (settings.EMBEDDING_MODEL_PATH or "").strip()
    if local and Path(local).is_dir():
        return local
    return settings.EMBEDDING_MODEL


@lru_cache(maxsize=1)
def make_embeddings():
    from langchain_huggingface import HuggingFaceEmbeddings

    # bge-m3: vetores normalizados, comparados por cosseno.
    return HuggingFaceEmbeddings(
        model_name=embedding_source(),
        encode_kwargs={"normalize_embeddings": True},
    )


@lru_cache(maxsize=1)
def embedding_tokenizer():
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(embedding_source())


def count_embedding_tokens(text: str) -> int:
    return len(embedding_tokenizer().encode(text, add_special_tokens=False))


def collection_metadata() -> dict:
    return {"hnsw:space": "cosine", INDEX_MODEL_KEY: settings.EMBEDDING_MODEL}


def check_index_model(index_metadata: dict | None, count: int) -> None:
    """Recusa a busca num índice gerado com outro modelo (coleção vazia passa)."""
    if count == 0:
        return
    indexed = (index_metadata or {}).get(INDEX_MODEL_KEY)
    if indexed != settings.EMBEDDING_MODEL:
        raise IndexModelMismatch(
            f"O índice foi gerado com o modelo {indexed or 'desconhecido (índice antigo)'}, "
            f"mas o DeepEdu usa {settings.EMBEDDING_MODEL}. Reindexe o acervo "
            "(python scripts/importar_indexador.py --recriar, ou python scripts/run_indexing.py)."
        )


def open_vectordb():
    """Abre a coleção do acervo, conferindo antes o modelo com que foi indexada."""
    from langchain_chroma import Chroma

    vectordb = Chroma(
        collection_name=COLLECTION_NAME,
        persist_directory=settings.CHROMA_DIR,
        embedding_function=make_embeddings(),
    )
    collection = vectordb._collection
    check_index_model(collection.metadata, collection.count())
    return vectordb
