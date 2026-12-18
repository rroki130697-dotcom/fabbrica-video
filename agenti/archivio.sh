#!/usr/bin/env bash
# Archivio permanente dei file prodotti dagli agenti (audio, immagini, video),
# salvato nel ramo "media" del repository, separato dal codice.
#
#   bash agenti/archivio.sh scarica          -> copia l'archivio in ./output
#   bash agenti/archivio.sh salva "messaggio" -> salva ./output nell'archivio
#   bash agenti/archivio.sh salva "messaggio" video/voce -> salva solo output/video/voce (agenti in parallelo)
set -euo pipefail

RAMO=media
CARTELLA=.archivio

prepara() {
  git config user.name "YtB.Vid. -AI"
  git config user.email "ytbvid-ai@users.noreply.github.com"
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
    # Piu' agenti possono salvare insieme (es. Voce e Archivista in parallelo):
    # se un altro ha salvato prima, si riparte dall'archivio aggiornato e si riprova.
    radice=$(pwd)
    [ -d "$CARTELLA" ] || prepara
    for tentativo in 1 2 3 4 5 6; do
      mkdir -p "$CARTELLA/output"
      if [ -n "${3:-}" ]; then
        mkdir -p "$CARTELLA/output/$3"
        cp -r "output/$3/." "$CARTELLA/output/$3/"
      else
        cp -r output/. "$CARTELLA/output/"
      fi
      git -C "$CARTELLA" add -A output
      if git -C "$CARTELLA" diff --cached --quiet; then
        echo "Niente di nuovo da salvare"; break
      fi
      git -C "$CARTELLA" commit -qm "${2:-Aggiornamento archivio}"
      if git -C "$CARTELLA" push -q origin "$RAMO"; then
        echo "Archivio salvato nel ramo $RAMO"; break
      fi
      [ "$tentativo" = 6 ] && { echo "Salvataggio non riuscito" >&2; exit 1; }
      echo "Un altro agente ha salvato prima: riprovo ($tentativo)"
      sleep $((RANDOM % 10 + 5))
      cd "$radice"; git worktree remove --force "$CARTELLA" 2>/dev/null || true; prepara
    done
    ;;
  *)
    echo "Uso: archivio.sh scarica | salva \"messaggio\"" >&2; exit 1 ;;
esac
