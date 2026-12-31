"""YtB.Vid. -AI — funzioni comuni agli agenti di testo.

- chiedi_ai(): sceglie il fornitore con la variabile AI_FORNITORE
    gemini     (predefinito, gratis) Gemini API, piano gratuito di Google AI Studio, chiave GEMINI_API_KEY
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

import annota  # noqa: F401  (motivo degli stop visibile nell'app)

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


FORNITORE = os.environ.get("AI_FORNITORE", "gemini")
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models/{modello}:generateContent"
# provati in ordine: se il primo e' al limite gratuito del giorno o non esiste, si passa al successivo
GEMINI_MODELLI = [m.strip() for m in os.environ.get(
    "GEMINI_MODELLI", "gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite").split(",") if m.strip()]


# la ricerca Google nel piano gratuito non c'e' su tutti i modelli: questi si provano per primi
GEMINI_MODELLI_RICERCA = [m.strip() for m in os.environ.get(
    "GEMINI_MODELLI_RICERCA", "gemini-2.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash-lite").split(",") if m.strip()]


def chiedi_gemini(istruzioni, richiesta, max_token=8000, cerca_google=False, fonti_trovate=None):
    """Gemini API, piano gratuito di Google AI Studio (chiave GEMINI_API_KEY nei Secrets, nessuna carta)."""
    chiave = os.environ.get("GEMINI_API_KEY")
    if not chiave:
        sys.exit("Manca GEMINI_API_KEY: creala gratis su aistudio.google.com e mettila nei Secrets di GitHub")
    corpo = {"system_instruction": {"parts": [{"text": istruzioni}]},
             "contents": [{"role": "user", "parts": [{"text": richiesta}]}],
             "generationConfig": {"maxOutputTokens": max_token, "temperature": 0.7,
                                  # tutti gli agenti rispondono in JSON: la modalita' JSON lo garantisce valido
                                  "responseMimeType": "application/json"}}
    if cerca_google:
        corpo["generationConfig"].pop("responseMimeType")  # non compatibile con la ricerca Google
        corpo["tools"] = [{"google_search": {}}]
    ultimo = ""
    modelli = list(GEMINI_MODELLI_RICERCA if cerca_google else GEMINI_MODELLI)
    # se tutti i modelli sono sovraccarichi (503) si fa un secondo giro dopo una pausa: i picchi durano pochi minuti
    giri = modelli + ["_pausa"] + modelli
    for modello in giri:
        if modello == "_pausa":
            if not any(c in ultimo for c in ("HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504")):
                break
            print("  tutti i modelli sono sovraccarichi: aspetto 3 minuti e faccio un secondo giro")
            time.sleep(180)
            continue
        for tentativo in range(3):
            try:
                r = requests.post(GEMINI_API.format(modello=modello), params={"key": chiave}, json=corpo, timeout=420)
            except requests.RequestException as e:
                # rete lenta o risposta troppo lunga: si tratta come un sovraccarico passeggero
                ultimo = f"{modello} HTTP 503: nessuna risposta ({e.__class__.__name__})"
                print(f"  {ultimo}, riprovo tra {30 * (tentativo + 1)}s")
                time.sleep(30 * (tentativo + 1))
                continue
            if r.status_code == 200:
                dati = r.json()
                candidati = dati.get("candidates") or []
                parti = (candidati[0].get("content") or {}).get("parts", []) if candidati else []
                testo = "".join(x.get("text", "") for x in parti if not x.get("thought"))
                if not testo:
                    ultimo = f"{modello}: risposta vuota ({candidati[0].get('finishReason') if candidati else dati.get('promptFeedback')})"
                    break
                if fonti_trovate is not None:
                    meta = candidati[0].get("groundingMetadata") or {}
                    for pezzo in meta.get("groundingChunks", []):
                        web = pezzo.get("web") or {}
                        if web.get("uri"):
                            fonti_trovate.append({"titolo": web.get("title", ""), "url": web["uri"]})
                    fonti_trovate.extend({"ricerca": q} for q in meta.get("webSearchQueries", []))
                uso = dati.get("usageMetadata") or {}
                print(f"  {modello}: {uso.get('promptTokenCount', 0)} token in, {uso.get('candidatesTokenCount', 0)} token out"
                      f" + {uso.get('thoughtsTokenCount', 0)} di ragionamento (piano gratuito)")
                if candidati[0].get("finishReason") == "MAX_TOKENS":
                    # il ragionamento conta nel limite: una risposta tagliata a meta' non e' JSON valido
                    print(f"  ATTENZIONE: risposta tagliata, limite di {max_token} token raggiunto (serve un max_token piu' alto)")
                return testo
            try:
                ultimo = f"{modello} HTTP {r.status_code}: " + r.json()["error"]["message"][:160].replace("\n", " ")
            except Exception:
                ultimo = f"{modello} HTTP {r.status_code}: {r.text[:160]}"
            if r.status_code in (500, 502, 503, 504) or (r.status_code == 429 and "PerMinute" in r.text):
                print(f"  {modello} occupato ({r.status_code}), riprovo tra {30 * (tentativo + 1)}s")
                time.sleep(30 * (tentativo + 1))
                continue
            break  # 404 modello inesistente, 429 limite giornaliero, ecc.: prova il modello successivo
        print(f"  {ultimo[:200]} -> provo il modello successivo")
    sys.exit(f"ERRORE Gemini: nessun modello disponibile. Ultimo errore: {ultimo}")


GEMINI_MODELLI_VISIONE = [m.strip() for m in os.environ.get(
    "GEMINI_MODELLI_VISIONE", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash").split(",") if m.strip()]


def guarda_immagini(istruzioni, richiesta, immagini, max_token=3000):
    """Gemini guarda le immagini (JPEG in bytes) e risponde in testo. Usa i modelli 'lite' (piu' richieste gratuite)."""
    import base64
    chiave = os.environ.get("GEMINI_API_KEY")
    if not chiave:
        raise RuntimeError("manca GEMINI_API_KEY")
    parti = [{"text": richiesta}]
    for i, img in enumerate(immagini, 1):
        parti += [{"text": f"Immagine {i}:"}, {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode()}}]
    corpo = {"system_instruction": {"parts": [{"text": istruzioni}]}, "contents": [{"role": "user", "parts": parti}],
             "generationConfig": {"maxOutputTokens": max_token, "temperature": 0.2}}
    ultimo = ""
    for modello in GEMINI_MODELLI_VISIONE:
        for tentativo in range(4):
            r = requests.post(GEMINI_API.format(modello=modello), params={"key": chiave}, json=corpo, timeout=180)
            if r.status_code == 200:
                c = (r.json().get("candidates") or [{}])[0]
                testo = "".join(x.get("text", "") for x in (c.get("content") or {}).get("parts", []) if not x.get("thought"))
                if testo:
                    return testo
                ultimo = f"{modello}: risposta vuota"
                break
            ultimo = f"{modello} HTTP {r.status_code}"
            if r.status_code in (500, 502, 503, 504) or (r.status_code == 429 and "PerMinute" in r.text):
                time.sleep(15 * (tentativo + 1))
                continue
            break
    raise RuntimeError(f"visione non disponibile: {ultimo}")


def chiedi_ai(istruzioni, richiesta, ricerca_web=False, max_token=8000):
    """Restituisce (testo, pagine_lette). Con Gemini gratuito niente ricerca web: le fonti le porta l'agente."""
    if FORNITORE == "anthropic":
        return chiedi_claude(istruzioni, richiesta, ricerca_web=ricerca_web, max_token=min(max(max_token, 8000), 16000))
    return chiedi_gemini(istruzioni, richiesta, max_token=max_token), []


def ripara_json(s):
    """Aggiunge le virgole mancanti fra due valori, toglie quelle prima di ] o }, toglie i punti delle migliaia."""
    fine_valore = r'("(?:[^"\\]|\\.)*"|\d|true|false|null|\]|\})'
    s = re.sub(fine_valore + r'(\s*\n\s*)(?=["{\[])', r"\1,\2", s)
    s = re.sub(r'("(?:[^"\\]|\\.)*")|,(\s*[\]}])', lambda m: m.group(1) or m.group(2), s)
    # numeri all'italiana fuori dalle stringhe: 270.000.000 -> 270000000, 46,5 dopo "lat": resta un problema a parte
    s = re.sub(r'("(?:[^"\\]|\\.)*")|(?<![\w.])(-?\d{1,3}(?:\.\d{3}){2,})(?![\w.])',
               lambda m: m.group(1) or m.group(2).replace(".", ""), s)
    return chiudi_parentesi(s)


def chiudi_parentesi(s):
    """Aggiunge la } o la ] dimenticata prima di una parentesi che chiude il livello sbagliato (es. '"..." ] }')."""
    fuori, pila, in_stringa, escape = [], [], False, False
    for c in s:
        if in_stringa:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_stringa = False
        elif c == '"':
            in_stringa = True
        elif c in "{[":
            pila.append(c)
        elif c in "}]":
            attesa = "{" if c == "}" else "["
            while pila and pila[-1] != attesa and attesa in pila:
                fuori.append("}" if pila.pop() == "{" else "]")
            if pila and pila[-1] == attesa:
                pila.pop()
        fuori.append(c)
    return "".join(fuori)


def estrai_json(testo):
    """Il primo oggetto JSON completo nella risposta."""
    blocco = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", testo, re.S)
    candidato = blocco.group(1) if blocco else testo[testo.find("{"): testo.rfind("}") + 1]
    try:
        return json.loads(candidato)
    except json.JSONDecodeError as e:
        try:  # difetti tipici delle risposte lunghe: virgola mancante o in piu'
            return json.loads(ripara_json(candidato))
        except json.JSONDecodeError:
            pass
        Path("output").mkdir(exist_ok=True)
        Path("output/_risposta_non_valida.txt").write_text(testo, encoding="utf-8")
        vicino = candidato[max(0, e.pos - 60): e.pos + 40].replace("\n", " ")
        print(f"  punto rotto: ...{vicino}...")
        sys.exit(f"ERRORE: risposta non in JSON valido ({e}); salvata in output/_risposta_non_valida.txt")


def chiedi_json(istruzioni, richiesta, max_token=8000, tentativi=3):
    """Come chiedi_ai + estrai_json, ma se la risposta arriva in JSON rotto la richiede (capita con le risposte lunghe)."""
    for k in range(tentativi):
        testo, _ = chiedi_ai(istruzioni, richiesta, max_token=max_token)
        try:
            return estrai_json(testo)
        except SystemExit as e:
            print(f"  risposta JSON non valida (tentativo {k + 1} di {tentativi}): {str(e)[:100]}")
    sys.exit(f"ERRORE: l'AI ha risposto {tentativi} volte con JSON non valido; ultima risposta in output/_risposta_non_valida.txt")


def leggi_json(percorso):
    return json.loads(Path(percorso).read_text(encoding="utf-8"))


def scrivi_json(percorso, dati):
    p = Path(percorso)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dati, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  salvato: {p}")
