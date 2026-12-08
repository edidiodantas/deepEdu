"""Importa o pacote do Indexador IPEIA para o Chroma do DeepEdu (Padrão IPEIA, PAD-05).

Uso (na pasta do projeto, com a .venv):
    python scripts/importar_indexador.py                  # lê INDEXADOR_JSONL do .env
    python scripts/importar_indexador.py caminho.jsonl
    python scripts/importar_indexador.py --recriar        # APAGA a coleção atual antes

Os trechos entram como estão (sem recortar de novo), com upsert pelo id. --recriar é
necessário na primeira importação depois da troca para o bge-m3, porque a coleção antiga
foi indexada com outro modelo.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.package_import import import_package  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("jsonl", nargs="?", help="pacote JSONL (padrão: INDEXADOR_JSONL do .env)")
    parser.add_argument("--recriar", action="store_true", help="apaga a coleção atual antes de importar")
    args = parser.parse_args()

    report = import_package(args.jsonl, recreate=args.recriar)
    print(f"Importação concluída: {report.chunks} trechos de {report.documents} documento(s), {report.images} imagens.")
    if report.over_chunk_size:
        print(f"Aviso: {len(report.over_chunk_size)} trecho(s) passam de CHUNK_CHILD_TOKENS (entraram como estão).")
    if report.missing_images:
        print(f"Aviso: {len(report.missing_images)} imagem(ns) não encontradas no disco, por exemplo:")
        for path in report.missing_images[:5]:
            print(f"  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
