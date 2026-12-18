#!/usr/bin/env bash
# YtB.Vid. -AI — passa il lavoro all'agente successivo della catena.
# Uso: bash agenti/passa.sh <workflow.yml> chiave=valore [chiave=valore ...]
# Serve GH_TOKEN (il token di GitHub Actions) e "permissions: actions: write" nel workflow.
set -euo pipefail
prossimo="$1"; shift
args=()
for kv in "$@"; do args+=(-f "$kv"); done
gh workflow run "$prossimo" --ref main "${args[@]}"
echo "Lavoro passato a: $prossimo ($*)"
