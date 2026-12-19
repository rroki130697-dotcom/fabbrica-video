"""YtB.Vid. -AI — Sceneggiatore.

Legge la ricerca del Ricercatore (output/<video>/ricerca.json) e scrive il copione:
  - output/<video>/copione.json  -> scene pronte per la Voce (stesso formato di voce/*.json)
                                    + titoli, testo miniatura, descrizione, controllo dei fatti
  - output/<video>/copione.md    -> lo stesso copione da leggere e approvare ("Tocca a te")

Uso:
  python agenti/sceneggiatore.py --video venezia_tronchi
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from comune import chiedi_ai, estrai_json, leggi_json, scrivi_json  # noqa: E402

VOCE_PREDEFINITA = {
    "voice_id": "vBBkmUl7lc8Vg5dwYUma",
    "impostazioni_voce": {"stability": 0.55, "similarity_boost": 0.8, "style": 0.15,
                          "use_speaker_boost": True, "speed": 1.0},
}

ISTRUZIONI = """Sei lo Sceneggiatore di YtB.Vid. -AI, canale YouTube italiano di documentari su grandi opere e ingegneria.
Scrivi copioni da leggere ad alta voce che tengono le persone incollate fino alla fine.
Regole di scrittura per la viralità (non negoziabili):
- Gancio nei primi 15 secondi: un'immagine mentale forte + un numero che sconvolge + una domanda che resta aperta.
  Mai iniziare con "Ciao", "Benvenuti", "In questo video" o con la storia dall'inizio.
- Il gancio promette una risposta che arriva solo alla fine (open loop). Ogni 60-90 secondi un nuovo mini-mistero o
  una rivelazione (re-hook) con frasi tipo "Ma qui c'è un problema." / "E nessuno se ne accorse per secoli."
- Frasi brevi, parlate, ritmo variabile. Seconda persona ("immagina", "guarda") quando aiuta. Niente elenchi letti.
- Ogni numero detto a voce deve essere arrotondato in modo pronunciabile e deve venire dalla ricerca.
- Niente fatti inventati: usi SOLO i fatti della ricerca fornita. Se un fatto e' incerto, lo dici a voce ("secondo le stime").
- Niente invito a iscriversi a meta' video; un solo invito breve alla fine, legato al prossimo mistero.
- Il titolo e il gancio promettono SOLO cio' che il copione mantiene con un fatto della ricerca. Ogni domanda aperta
  nel gancio o nel luogo comune DEVE avere la sua risposta esplicita piu' avanti (es. se dici "il legno marcisce",
  devi spiegare perche' li' non marcisce). Se la ricerca non ha la risposta, non aprire quella domanda.
- Anche l'anticipazione finale del prossimo video non contiene fatti non presenti nella ricerca: niente record
  ("il piu' grande del mondo") senza fonte. Puoi anticipare solo con una domanda.
- Resta sull'argomento: ogni scena deve servire alla domanda del gancio. Niente statistiche fuori tema.
- Scrivi in italiano naturale, numeri a parole quando suonano meglio letti.
Rispondi solo con JSON valido."""


def scrivi_copione(video, canale, ricerca, parole, note=None):
    richiesta = f"""Canale: {canale['nome']} — nicchia: {canale['nicchia']}
Serie disponibili: {', '.join(canale['serie'])}
Struttura obbligatoria in 6 scene, in quest'ordine:
{chr(10).join(f'{i}. {p}' for i, p in enumerate(canale['struttura_video'], 1))}
Regole del canale: {' | '.join(canale['regole'])}

Idea del video: {ricerca.get('idea')}
Lunghezza: circa {parole} parole in totale (circa {round(parole / 125)} minuti letti).

RICERCA (unica fonte di fatti; i numeri tra [] sono le fonti):
{json.dumps({k: ricerca.get(k) for k in ('sintesi', 'cronologia', 'numeri', 'luogo_comune', 'colpo_di_scena',
                                          'italia_oggi', 'contraddizioni', 'da_verificare', 'pubblico', 'fonti')},
            ensure_ascii=False)}

Formato:
{{"titolo_lavoro":"", "serie":"",
 "titoli":["3 titoli YouTube diversi, max 60 caratteri, curiosita' senza clickbait falso"],
 "testo_miniatura":["3 proposte, max 4 parole ciascuna"],
 "idea_miniatura":"cosa si vede nella miniatura",
 "scene":[{{"id":"01-gancio","titolo":"","testo":"testo da leggere, paragrafi separati da \\n\\n",
           "immagini":["cosa mostrare mentre si sente questa parte"]}}],
 "fatti_usati":[{{"frase":"frase del copione con un fatto","fonti":[1]}}],
 "domande_aperte":[{{"domanda":"domanda aperta nel gancio o nel luogo comune","risposta_in_scena":"id scena","risposta":""}}],
 "descrizione":"descrizione YouTube di 3-4 righe, senza fonti (le aggiunge il programma)"}}
Gli id delle scene: 01-gancio, 02-luogo-comune, 03-come-funziona, 04-colpo-di-scena, 05-italia, 06-finale."""
    if note:
        richiesta += f"""

ATTENZIONE: il Controllo qualità ha bocciato la versione precedente. Risolvi TUTTI questi problemi:
{json.dumps(note, ensure_ascii=False)}"""
    testo, _ = chiedi_ai(ISTRUZIONI, richiesta, max_token=16000)
    return estrai_json(testo)


def controlla(copione, ricerca):
    """Controlli automatici: struttura, gancio, fonti dei fatti. Restituisce l'elenco dei problemi."""
    problemi = []
    scene = copione.get("scene", [])
    if len(scene) != 6:
        problemi.append(f"le scene sono {len(scene)} invece di 6")
    if scene:
        gancio = scene[0].get("testo", "")
        primi = " ".join(gancio.split()[:40]).lower()
        if re.search(r"\b(ciao|benvenut|in questo video)\b", primi):
            problemi.append("il gancio inizia con un saluto o 'in questo video'")
        if not re.search(r"\d|\b(mille|cento|milion|miliard|metri|chilometri|anni|tonnellate)\b", primi):
            problemi.append("nei primi secondi del gancio manca un numero")
    n_fonti = {f.get("n") for f in ricerca.get("fonti", [])}
    for f in copione.get("fatti_usati", []):
        if not f.get("fonti") or not set(f["fonti"]) <= n_fonti:
            problemi.append(f"fatto senza fonte valida: {f.get('frase', '')[:80]}")
    for d in copione.get("domande_aperte", []):
        if not d.get("risposta"):
            problemi.append(f"domanda lasciata senza risposta: {d.get('domanda', '')[:80]}")
    for t in copione.get("titoli", []):
        if len(t) > 70:
            problemi.append(f"titolo troppo lungo ({len(t)}): {t}")
    return problemi


def in_markdown(copione, ricerca, problemi):
    fonti = {f.get("n"): f for f in ricerca.get("fonti", [])}
    righe = [f"# {copione.get('titolo_lavoro', '')}", "",
             f"Serie: {copione.get('serie', '')} · {copione['parole']} parole · circa {copione['minuti']} minuti · "
             f"{copione['caratteri']} caratteri per la voce", "", "## Titoli"]
    righe += [f"- {t}" for t in copione.get("titoli", [])]
    righe += ["", "## Miniatura", f"Testo: {' / '.join(copione.get('testo_miniatura', []))}",
              f"Immagine: {copione.get('idea_miniatura', '')}", ""]
    for s in copione.get("scene", []):
        righe += [f"## {s['id']} — {s.get('titolo', '')}", "", s.get("testo", ""), ""]
        if s.get("immagini"):
            righe += ["*Immagini:* " + "; ".join(s["immagini"]), ""]
    righe += ["## Fatti e fonti"]
    for f in copione.get("fatti_usati", []):
        righe.append(f"- {f.get('frase', '')} " + " ".join(f"[{n}]" for n in f.get("fonti", [])))
    righe += ["", "## Fonti"] + [f"{n}. {f.get('titolo', '')} — {f.get('url', '')}" for n, f in sorted(fonti.items(), key=lambda x: x[0] or 0)]
    righe += ["", "## Controlli automatici"] + ([f"- ⚠️ {p}" for p in problemi] or ["- tutto a posto"])
    return "\n".join(righe)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--parole", type=int, default=1000, help="lunghezza del copione (1000 parole = circa 8 minuti con la voce Gemini)")
    p.add_argument("--tentativo", type=int, default=1)
    a = p.parse_args()
    note = None
    if a.tentativo > 1 and os.path.exists(f"output/{a.video}/controllo_copione.json"):
        cq = leggi_json(f"output/{a.video}/controllo_copione.json")
        note = cq.get("problemi_gravi", []) + [f"{c.get('vecchia')} -> {c.get('nuova')}" for c in cq.get("correzioni_applicate", [])]
        print(f"  riscrittura richiesta dal Controllo qualità: {len(note)} note")

    canale = leggi_json("config/canale.json")
    percorso = f"output/{a.video}/ricerca.json"
    if not os.path.exists(percorso):
        sys.exit(f"Manca {percorso}: prima deve lavorare il Ricercatore (compito 'fonti')")
    ricerca = leggi_json(percorso)
    print(f"Sceneggiatore · {a.video} · {len(ricerca.get('fonti', []))} fonti in ingresso")

    copione, problemi = None, []
    for tentativo in range(2):  # se i controlli trovano problemi gravi, riscrive una volta
        copione = scrivi_copione(a.video, canale, ricerca, a.parole, note)
        problemi = controlla(copione, ricerca)
        gravi = [x for x in problemi if "scene sono" in x or "gancio" in x or "senza risposta" in x]
        if not gravi:
            break
        print(f"  tentativo {tentativo + 1}: {'; '.join(gravi)} -> riscrivo")

    testo_totale = " ".join(s.get("testo", "") for s in copione.get("scene", []))
    copione["parole"] = len(testo_totale.split())
    copione["minuti"] = round(copione["parole"] / 125, 1)  # voce Gemini accelerata: circa 125 parole al minuto
    copione["caratteri"] = len(testo_totale)
    copione["video"] = a.video
    copione = {**VOCE_PREDEFINITA, "pausa_tra_scene_secondi": 0.8, **copione,
               "fonti": ricerca.get("fonti", []), "controlli": problemi, "approvato": False}
    scrivi_json(f"output/{a.video}/copione.json", copione)
    with open(f"output/{a.video}/copione.md", "w", encoding="utf-8") as f:
        f.write(in_markdown(copione, ricerca, problemi))
    print(f"  salvato: output/{a.video}/copione.json e copione.md")
    print(f"  {copione['parole']} parole, circa {copione['minuti']} minuti, {copione['caratteri']} caratteri per la voce")
    for d in copione.get("domande_aperte", []):
        if not d.get("risposta"):
            problemi.append(f"domanda lasciata senza risposta: {d.get('domanda', '')[:80]}")
    for t in copione.get("titoli", []):
        print(f"  titolo: {t}")
    print("  gancio: " + " ".join(copione["scene"][0]["testo"].split()[:45]) + " ...")
    print(f"  controlli: {'; '.join(problemi) if problemi else 'tutto a posto'}")


if __name__ == "__main__":
    main()
