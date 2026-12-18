"""YtB.Vid. -AI — funzioni comuni agli agenti di testo.

- chiedi_ai(): sceglie il fornitore con la variabile AI_FORNITORE
    github     (predefinito, gratis) GitHub Models con il GITHUB_TOKEN delle Actions, nessuna chiave da creare
    anthropic  Claude con ANTHROPIC_API_KEY, con ricerca web opzionale
- chiedi_claude(): chiama l'Anthropic API (chiave ANTHROPIC_API_KEY nei Secrets), con ricerca web opzionale
- estrai_json(): prende il JSON dalla risposta, anche se Claude aggiunge testo intorno
- leggi_json() / scrivi_json(): file con il formato fisso che fa da contratto tra agenti
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

API = "https://api.anthropic.com/v1/messages"
MODELLO = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
STRUMENTO_WEB = os.environ.get("ANTHROPIC_WEB_SEARCH_TOOL", "web_search_20250305")


def chiedi_claude(istruzioni, richiesta, ricerca_web=False, max_ricerche=8, max_token=8000):
    """Restituisce (testo, fonti). 'fonti' = lista di {titolo, url} usate dalla ricerca web."""
    chiave = os.environ.get("ANTHROPIC_API_KEY")
    if not chiave:
        sys.exit("Manca ANTHROPIC_API_KEY: va messa nei Secrets di GitHub, non nel codice")
    corpo = {
        "model": MODELLO,
        "max_tokens": max_token,
        "system": istruzioni,
        "messages": [{"role": "user", "content": richiesta}],
    }
    if ricerca_web:
        corpo["tools"] = [{"type": STRUMENTO_WEB, "name": "web_search", "max_uses": max_ricerche}]
    intestazioni = {"x-api-key": chiave, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    for tentativo in range(4):
        r = requests.post(API, headers=intestazioni, json=corpo, timeout=600)
        if r.status_code == 200:
            break
        if r.status_code in (429, 500, 502, 503, 529):
            attesa = 15 * (tentativo + 1)
            print(f"  Claude occupato ({r.status_code}), riprovo tra {attesa}s")
            time.sleep(attesa)
            continue
        sys.exit(f"ERRORE Anthropic {r.status_code}: {r.text[:400]}")
    else:
        sys.exit("ERRORE: Anthropic non risponde dopo 4 tentativi")

    dati = r.json()
    testo = "".join(b.get("text", "") for b in dati.get("content", []) if b.get("type") == "text")
    fonti, viste = [], set()
    for b in dati.get("content", []):
        if b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
            for x in b["content"]:
                if x.get("url") and x["url"] not in viste:
                    viste.add(x["url"])
                    fonti.append({"titolo": x.get("title", ""), "url": x["url"]})
    uso = dati.get("usage", {})
    print(f"  Claude: {uso.get('input_tokens', 0)} token in, {uso.get('output_tokens', 0)} token out"
          + (f", {len(fonti)} pagine web lette" if ricerca_web else ""))
    return testo, fonti


FORNITORE = os.environ.get("AI_FORNITORE", "github")
GITHUB_API = "https://models.github.ai/inference/chat/completions"
GITHUB_MODELLO = os.environ.get("GITHUB_MODELLO", "openai/gpt-4o")


def chiedi_github(istruzioni, richiesta, max_token=4000):
    """GitHub Models: gratis con limiti, solo dentro GitHub Actions (permesso models: read)."""
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("Manca GITHUB_TOKEN: GitHub Models funziona dentro GitHub Actions con 'permissions: models: read'")
    corpo = {"model": GITHUB_MODELLO, "max_tokens": max_token, "temperature": 0.7,
             "messages": [{"role": "system", "content": istruzioni}, {"role": "user", "content": richiesta}]}
    intestazioni = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                    "Accept": "application/json", "X-GitHub-Api-Version": "2022-11-28"}
    for tentativo in range(5):
        r = requests.post(GITHUB_API, headers=intestazioni, json=corpo, timeout=300)
        if r.status_code == 200:
            break
        if r.status_code in (429, 500, 502, 503):
            attesa = int(r.headers.get("retry-after", 0) or 20 * (tentativo + 1))
            print(f"  GitHub Models occupato ({r.status_code}), riprovo tra {attesa}s")
            time.sleep(min(attesa, 120))
            continue
        sys.exit(f"ERRORE GitHub Models {r.status_code}: {r.text[:400]}")
    else:
        sys.exit("ERRORE: GitHub Models non risponde (probabile limite gratuito raggiunto per oggi)")
    try:
        dati = r.json()
    except ValueError:
        sys.exit(f"ERRORE GitHub Models: risposta non JSON (HTTP {r.status_code}, {r.headers.get('content-type')}): {r.text[:500]!r}")
    uso = dati.get("usage") or {}
    print(f"  {GITHUB_MODELLO}: {uso.get('prompt_tokens', 0)} token in, {uso.get('completion_tokens', 0)} token out (gratis)")
    return dati["choices"][0]["message"]["content"]


def chiedi_ai(istruzioni, richiesta, ricerca_web=False, max_token=4000):
    """Restituisce (testo, pagine_lette). Con GitHub Models non c'e' ricerca web: le fonti le porta l'agente."""
    if FORNITORE == "anthropic":
        return chiedi_claude(istruzioni, richiesta, ricerca_web=ricerca_web, max_token=max(max_token, 8000))
    return chiedi_github(istruzioni, richiesta, max_token=max_token), []


def estrai_json(testo):
    """Il primo oggetto JSON completo nella risposta."""
    blocco = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", testo, re.S)
    candidato = blocco.group(1) if blocco else testo[testo.find("{"): testo.rfind("}") + 1]
    try:
        return json.loads(candidato)
    except json.JSONDecodeError as e:
        Path("output").mkdir(exist_ok=True)
        Path("output/_risposta_non_valida.txt").write_text(testo, encoding="utf-8")
        sys.exit(f"ERRORE: risposta non in JSON valido ({e}); salvata in output/_risposta_non_valida.txt")


def leggi_json(percorso):
    return json.loads(Path(percorso).read_text(encoding="utf-8"))


def scrivi_json(percorso, dati):
    p = Path(percorso)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dati, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  salvato: {p}")
