"""Padrão IPEIA para RAGs (PAD-01 a PAD-06) no DeepEdu."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("AUDIT_PHONE_SALT", "test-salt-for-unit-tests-only")

from langchain_core.documents import Document

from app.core.config import Settings, settings
from app.rag import package_import
from app.rag.chunk_images import chunk_images, image_file
from app.rag.embeddings import IndexModelMismatch, check_index_model, collection_metadata
from app.rag.package_import import PackageFormatError, import_package, read_package, to_chroma_metadata
from app.rag.sources import source_summary


def _row(chunk_id, text="Área do círculo: [FÓRMULA 1] A = πr².", folder="/pacote", **meta):
    metadata = {
        "artifact_id": "art",
        "document_id": "d" * 64,
        "document_name": "Matemática Volume Único.pdf",
        "document_key": "Matematica.pdf",
        "chunk_index": 0,
        "pages": [12, 13],
        "image_files": [f"{folder}/images/p12.webp"],
        "figure_files": [f"{folder}/images/f1.png"],
        "formula_image_files": [None, f"{folder}/images/formula1.png"],
        "source_file": f"{folder}/sources/{'d' * 64}.pdf",
        "extraction_method": "native",
        "ocr_used": False,
    }
    metadata.update(meta)
    return {"id": chunk_id, "text": text, "metadata": metadata}


def _write_jsonl(path: Path, rows) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def _fake_embed(texts):
    # Vetores fixos de 1024 dimensões (o tamanho do bge-m3), sem carregar o modelo.
    return [[float(len(t) % 7 + 1)] + [0.0] * 1023 for t in texts]


class ConfigTests(unittest.TestCase):
    def test_defaults_follow_padrao_ipeia(self):
        defaults = Settings(_env_file=None)
        self.assertEqual(defaults.EMBEDDING_MODEL, "BAAI/bge-m3")
        self.assertEqual(defaults.CHUNK_CHILD_TOKENS, 512)
        self.assertEqual(defaults.CHUNK_OVERLAP_TOKENS, 64)
        # Cabem RETRIEVAL_TOP_K trechos de 512 no contexto do LLM.
        self.assertGreaterEqual(defaults.RAG_CONTEXT_MAX_TOKENS, 1600)
        self.assertGreaterEqual(defaults.RAG_CONTEXT_MAX_TOKENS, defaults.RETRIEVAL_TOP_K * 512)

    def test_env_examples_follow_padrao_ipeia(self):
        root = Path(__file__).resolve().parents[1]
        for name in (".env.example", ".env.local.example", ".env.nuvem.example"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertIn("EMBEDDING_MODEL=BAAI/bge-m3\n", text, name)
            self.assertIn("CHUNK_CHILD_TOKENS=512\n", text, name)
            self.assertIn("CHUNK_OVERLAP_TOKENS=64\n", text, name)


class IndexModelTests(unittest.TestCase):
    def test_refuses_index_built_with_other_model(self):
        with self.assertRaises(IndexModelMismatch):
            check_index_model({"embedding_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"}, 10)
        with self.assertRaises(IndexModelMismatch):
            check_index_model({"hnsw:space": "cosine"}, 10)  # índice antigo, sem registro

    def test_accepts_same_model_and_empty_collection(self):
        check_index_model(collection_metadata(), 10)
        check_index_model(None, 0)


class PackageReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_rows_and_last_duplicate_wins(self):
        path = _write_jsonl(self.dir / "p.jsonl", [_row("c1", "a"), _row("c2", "b"), _row("c1", "c")])
        rows = read_package(path)
        self.assertEqual([(r["id"], r["text"]) for r in rows], [("c2", "b"), ("c1", "c")])

    def test_rejects_row_without_id_or_text(self):
        path = _write_jsonl(self.dir / "p.jsonl", [{"id": "", "text": "x", "metadata": {}}])
        with self.assertRaises(PackageFormatError):
            read_package(path)
        path = _write_jsonl(self.dir / "q.jsonl", [{"id": "c", "text": "  ", "metadata": {}}])
        with self.assertRaises(PackageFormatError):
            read_package(path)

    def test_metadata_keeps_pad06_fields(self):
        meta = to_chroma_metadata(_row("c9"))
        for key in ("document_name", "page_indices", "chunk_id", "source_file",
                    "image_files", "figure_files", "formula_image_files"):
            self.assertIn(key, meta)
        self.assertEqual(meta["chunk_id"], "c9")
        self.assertEqual(json.loads(meta["page_indices"]), [11, 12])
        self.assertEqual(meta["page"], 11)
        self.assertEqual(json.loads(meta["formula_image_files"]), ["/pacote/images/formula1.png"])
        # O Chroma só aceita valores simples.
        self.assertTrue(all(isinstance(v, (str, int, float, bool)) for v in meta.values()))


class ImagesTests(unittest.TestCase):
    def test_images_ordered_figures_formulas_page(self):
        meta = to_chroma_metadata(_row("c1", image_files=["/pacote/images/f1.png", "/pacote/images/p12.webp"]))
        images = chunk_images(meta)
        self.assertEqual(
            [(i["kind"], i["path"]) for i in images],
            [("figura", "/pacote/images/f1.png"), ("fórmula", "/pacote/images/formula1.png"),
             ("página", "/pacote/images/p12.webp")],
        )

    def test_image_file_only_existing_images_of_the_chunk(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "f.png"
            png.write_bytes(b"\x89PNG")
            pdf = Path(tmp) / "s.pdf"
            pdf.write_bytes(b"%PDF")
            meta = {"figure_files": json.dumps([str(png), str(pdf)]), "image_files": json.dumps(["/nao/existe.png"])}
            self.assertEqual(image_file(meta, 0), png)
            self.assertIsNone(image_file(meta, 1))  # não é imagem
            self.assertIsNone(image_file(meta, 2))  # não existe
            self.assertIsNone(image_file(meta, 3))  # fora da lista
            self.assertIsNone(image_file(None, 0))

    def test_source_summary_links_images_of_cited_chunk(self):
        doc = Document(page_content="texto", metadata=to_chroma_metadata(_row("livro:c1")))
        [src] = source_summary([doc])
        self.assertEqual(src["file"], "Matemática Volume Único.pdf")
        self.assertEqual(src["page"], 12)
        self.assertEqual([i["kind"] for i in src["images"]], ["figura", "fórmula", "página"])
        self.assertEqual(src["images"][1]["url"], "/imagem?trecho=livro%3Ac1&n=1")

    def test_source_summary_without_images(self):
        [src] = source_summary([Document(page_content="abc", metadata={"source": "notas.txt", "page": 0})])
        self.assertEqual(src["images"], [])
        self.assertEqual(src["page"], 1)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.jsonl = base / "deepedu_materials.jsonl"
        self.patches = [
            patch.object(settings, "CHROMA_DIR", str(base / "chroma")),
            patch.object(settings, "INDEX_VERSIONS_DIR", str(base / "versions")),
            patch.object(package_import, "count_embedding_tokens", lambda text: len(text.split())),
            patch("app.audit.service.log_event"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        from app.rag.index_versions import _reset_chroma_cache

        _reset_chroma_cache()
        self.tmp.cleanup()

    def _collection(self):
        import chromadb

        return chromadb.PersistentClient(path=settings.CHROMA_DIR).get_collection("deepedu_materials")

    def test_import_upserts_by_id_without_rechunking(self):
        long_text = "palavra " * 900  # maior que 512 tokens: entra inteiro, sem recorte
        _write_jsonl(self.jsonl, [_row("c1"), _row("c2", long_text)])
        report = import_package(self.jsonl, embed_documents=_fake_embed)
        self.assertEqual(report.chunks, 2)
        self.assertEqual(report.over_chunk_size, ["c2"])
        self.assertEqual(len(report.missing_images), 6)

        collection = self._collection()
        self.assertEqual(collection.metadata["embedding_model"], "BAAI/bge-m3")
        stored = collection.get(ids=["c2"], include=["documents", "metadatas"])
        self.assertEqual(stored["documents"][0], long_text)
        self.assertEqual(stored["metadatas"][0]["chunk_id"], "c2")

        # Importar de novo substitui (upsert pelo id), não duplica.
        _write_jsonl(self.jsonl, [_row("c1", "novo texto"), _row("c2", long_text)])
        import_package(self.jsonl, embed_documents=_fake_embed)
        collection = self._collection()
        self.assertEqual(collection.count(), 2)
        self.assertEqual(collection.get(ids=["c1"])["documents"][0], "novo texto")

    def test_refuses_collection_of_other_model_unless_recreate(self):
        import chromadb

        client = chromadb.PersistentClient(path=settings.CHROMA_DIR)
        old = client.create_collection("deepedu_materials", metadata={"hnsw:space": "cosine"})
        old.add(ids=["antigo"], documents=["x"], embeddings=[[0.1] * 384])
        _write_jsonl(self.jsonl, [_row("c1")])
        with self.assertRaises(IndexModelMismatch):
            import_package(self.jsonl, embed_documents=_fake_embed)
        import_package(self.jsonl, recreate=True, embed_documents=_fake_embed)
        collection = self._collection()
        self.assertEqual(collection.count(), 1)
        self.assertEqual(collection.get()["ids"], ["c1"])

    def test_relative_paths_resolve_against_jsonl_folder(self):
        # Indexador 0.13+: arquivos em <coleção>_arquivos/, caminhos relativos ao JSONL.
        folder = "deepedu_materials_arquivos"
        files = Path(self.tmp.name) / folder
        (files / "images").mkdir(parents=True)
        (files / "sources").mkdir()
        for name in ("images/p12.webp", "images/f1.png", "images/formula1.png", f"sources/{'d' * 64}.pdf"):
            (files / name).write_bytes(b"x")
        _write_jsonl(self.jsonl, [_row("c1", folder=folder)])
        report = import_package(self.jsonl, embed_documents=_fake_embed)
        self.assertEqual(report.missing_images, [])
        stored = self._collection().get(ids=["c1"], include=["metadatas"])["metadatas"][0]
        figure = json.loads(stored["figure_files"])[0]
        self.assertEqual(figure, str((files / "images" / "f1.png").resolve()))
        self.assertTrue(Path(stored["source_file"]).is_absolute())

    def test_rejects_chunk_over_model_limit(self):
        _write_jsonl(self.jsonl, [_row("c1", "x " * 9000)])
        with self.assertRaises(PackageFormatError):
            import_package(self.jsonl, embed_documents=_fake_embed)


class ImageEndpointTests(unittest.TestCase):
    def test_serves_only_images_linked_to_chunk(self):
        from fastapi.testclient import TestClient

        from app.api import main

        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "f.png"
            png.write_bytes(b"\x89PNG\r\n")
            meta = {"figure_files": json.dumps([str(png)])}
            client = TestClient(main.app)
            with patch.object(main, "stored_chunk_metadata", lambda chunk: meta if chunk == "c1" else None):
                ok = client.get("/imagem", params={"trecho": "c1", "n": 0})
                self.assertEqual(ok.status_code, 200)
                self.assertEqual(ok.headers["content-type"], "image/png")
                self.assertEqual(client.get("/imagem", params={"trecho": "c1", "n": 5}).status_code, 404)
                self.assertEqual(client.get("/imagem", params={"trecho": "outro", "n": 0}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
