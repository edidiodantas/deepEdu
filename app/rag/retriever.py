from langchain.retrievers import EnsembleRetriever
from langchain_community.retrievers import BM25Retriever

from app.core.config import settings
from app.rag.embeddings import open_vectordb
from app.rag.indexer import load_indexed_documents


def build_hybrid_retriever():
    # PAD-01: open_vectordb recusa um índice gerado com outro modelo de embedding.
    vectordb = open_vectordb()
    vector_retriever = vectordb.as_retriever(search_kwargs={"k": max(settings.RETRIEVAL_TOP_K, 10)})

    # BM25 só nos chunks já indexados (mesma granularidade do Chroma).
    chunk_docs = load_indexed_documents()
    if not chunk_docs:
        raise ValueError(
            "Nenhum material indexado no Chroma. "
            "Adicione arquivos em data/materials e execute: "
            "python scripts/run_indexing.py"
        )
    bm25 = BM25Retriever.from_documents(chunk_docs)
    bm25.k = max(settings.RETRIEVAL_TOP_K, 10)

    return EnsembleRetriever(
        retrievers=[bm25, vector_retriever],
        weights=[0.35, 0.65],
    )
