#!/usr/bin/env bash
# Monta data/models/bge-m3 a partir de um cache do Hugging Face já baixado (sem baixar nada).
# Por quê: o snapshot "main" do BAAI/bge-m3 traz só pytorch_model.bin, que o torch < 2.6
# se recusa a abrir; o model.safetensors vem noutro snapshot. A pasta local junta os dois
# (por links simbólicos, sem copiar 2 GB). Uso:
#   scripts/montar_bge_m3_local.sh [/caminho/do/hub]   (padrão: /mnt/nvme/ed-dio/huggingface/hub)
# Depois, no .env: EMBEDDING_MODEL_PATH=./data/models/bge-m3
set -euo pipefail
HUB="${1:-/mnt/nvme/ed-dio/huggingface/hub}"
REPO="$HUB/models--BAAI--bge-m3"
[[ -f "$REPO/refs/main" ]] || { echo "bge-m3 não encontrado em $HUB" >&2; exit 1; }
MAIN="$REPO/snapshots/$(cat "$REPO/refs/main")"
SAFE="$(ls "$REPO"/snapshots/*/model.safetensors 2>/dev/null | head -n1 || true)"
[[ -n "$SAFE" ]] || { echo "o cache do bge-m3 em $HUB não tem model.safetensors" >&2; exit 1; }
DEST="$(dirname "$0")/../data/models/bge-m3"
mkdir -p "$DEST"
for f in "$MAIN"/*; do
  name="$(basename "$f")"
  [ "$name" = "pytorch_model.bin" ] && continue
  ln -sfn "$(readlink -f "$f")" "$DEST/$name"
done
ln -sfn "$(readlink -f "$SAFE")" "$DEST/model.safetensors"
echo "bge-m3 local montado em $(readlink -f "$DEST")"
