#!/usr/bin/env bash
# Archivio permanente dei file prodotti dagli agenti (audio, immagini, video),
# salvato nel ramo "media" del repository, separato dal codice.
#
#   bash agenti/archivio.sh scarica          -> copia l'archivio in ./output
#   bash agenti/archivio.sh salva "messaggio" -> salva ./output nell'archivio
set -euo pipefail

RAMO=media
CARTELLA=.archivio

prepara() {
  git config user.name "Fabbrica Video"
  git config user.email "fabbrica-video@users.noreply.github.com"
  rm -rf "$CARTELLA"
  if git fetch --depth 1 origin "$RAMO" 2>/dev/null; then
    git worktree add -q "$CARTELLA" FETCH_HEAD
    git -C "$CARTELLA" checkout -q -B "$RAMO"
  else
    # primo salvataggio: il ramo non esiste ancora
    git worktree add -q --detach "$CARTELLA"
    git -C "$CARTELLA" checkout -q --orphan "$RAMO"
    git -C "$CARTELLA" rm -rfq . 2>/dev/null || true
  fi
}

case "${1:-}" in
  scarica)
    prepara
    mkdir -p output
    if [ -d "$CARTELLA/output" ]; then cp -r "$CARTELLA/output/." output/; fi
    echo "Archivio scaricato: $(find output -type f | wc -l) file"
    ;;
  salva)
    [ -d "$CARTELLA" ] || prepara
    mkdir -p "$CARTELLA/output"
    cp -r output/. "$CARTELLA/output/"
    cd "$CARTELLA"
    git add -A output
    if git diff --cached --quiet; then
      echo "Niente di nuovo da salvare"
    else
      git commit -qm "${2:-Aggiornamento archivio}"
      git push -q origin "$RAMO"
      echo "Archivio salvato nel ramo $RAMO"
    fi
    ;;
  *)
    echo "Uso: archivio.sh scarica | salva \"messaggio\"" >&2; exit 1 ;;
esac
