"""YtB.Vid. -AI — Controllo qualità del copione.

Rilegge output/<video>/copione.json contro output/<video>/ricerca.json:
  - ogni frase con un fatto (numeri, date, record, nomi) deve essere sostenuta dalla ricerca
  - titoli e miniatura non promettono nulla che il video non mantenga
  - le domande aperte vengono chiuse, il gancio funziona, si resta sull'argomento
Le correzioni sicure (sostituzione di una frase) vengono applicate da sole.
Esito in output/<video>/controllo_copione.json:
  "approvato"   -> la catena prosegue
  "da_riscrivere" -> il copione torna al Sceneggiatore con le note (al massimo 2 volte)

Uso:
  python agenti/controllo_copione.py --video venezia_tronchi
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from comune import chiedi_ai, estrai_json, leggi_json, scrivi_json  # noqa: E402

ISTRUZIONI = """Sei il Controllo qualità di YtB.Vid. -AI. Sei severo e preciso: un video con un fatto sbagliato
danneggia il canale. Confronti il copione con la ricerca, che e' l'UNICA fonte valida.
Un fatto e' sostenuto solo se la ricerca lo dice (anche con parole diverse o numeri arrotondati).
Non correggi lo stile se non serve: correggi fatti, promesse non mantenute e problemi che fanno abbandonare il video.
Rispondi solo con JSON valido."""


def controlla(copione, ricerca):
    richiesta = f"""RICERCA (unica fonte valida):
{json.dumps({k: ricerca.get(k) for k in ('sintesi', 'cronologia', 'numeri', 'luogo_comune', 'colpo_di_scena',
                                          'italia_oggi', 'contraddizioni', 'da_verificare')}, ensure_ascii=False)}

COPIONE:
titoli: {json.dumps(copione.get('titoli'), ensure_ascii=False)}
testo miniatura: {json.dumps(copione.get('testo_miniatura'), ensure_ascii=False)}
{json.dumps([{'id': s['id'], 'testo': s['testo']} for s in copione.get('scene', [])], ensure_ascii=False)}

Controlla:
1. Ogni frase con un fatto (numero, data, misura, record, nome, causa) e' sostenuta dalla ricerca?
   Se no: proponi la frase corretta usando solo la ricerca, oppure la frase senza quel fatto.
2. Titoli e testo miniatura promettono solo cose che il copione mantiene con fatti della ricerca?
3. Ogni domanda aperta nel gancio ha una risposta esplicita piu' avanti?
4. Il gancio (primi 15 secondi) ha un numero forte e una domanda che resta aperta? Si resta sull'argomento?
5. Voti da 1 a 10: gancio, ritmo, chiarezza, accuratezza.

"vecchia" deve essere copiata ESATTAMENTE dal copione (una frase intera), cosi' il programma la sostituisce.
Formato:
{{"correzioni":[{{"dove":"id scena oppure titoli oppure miniatura","vecchia":"","nuova":"","motivo":""}}],
 "problemi_gravi":["problema che una correzione di frase non basta a risolvere (es. gancio debole, scena fuori tema)"],
 "voti":{{"gancio":0,"ritmo":0,"chiarezza":0,"accuratezza":0}},
 "giudizio":"due righe"}}"""
    testo, _ = chiedi_ai(ISTRUZIONI, richiesta, max_token=12000)
    return estrai_json(testo)


def applica(copione, correzioni):
    applicate, fallite = [], []
    for c in correzioni:
        vecchia, nuova, dove = c.get("vecchia", ""), c.get("nuova", ""), c.get("dove", "")
        if not vecchia:
            continue
        fatto = False
        if dove in ("titoli", "miniatura"):
            chiave = "titoli" if dove == "titoli" else "testo_miniatura"
            lista = copione.get(chiave, [])
            for i, t in enumerate(lista):
                if t.strip() == vecchia.strip() or vecchia in t:
                    lista[i] = nuova if t.strip() == vecchia.strip() else t.replace(vecchia, nuova)
                    fatto = True
        else:
            for s in copione.get("scene", []):
                if (dove in ("", s["id"]) or dove not in [x["id"] for x in copione["scene"]]) and vecchia in s["testo"]:
                    s["testo"] = s["testo"].replace(vecchia, nuova)
                    fatto = True
                    break
        (applicate if fatto else fallite).append(c)
    copione["titoli"] = [t for t in copione.get("titoli", []) if t.strip()]
    return applicate, fallite


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--tentativo", type=int, default=1)
    a = p.parse_args()

    copione = leggi_json(f"output/{a.video}/copione.json")
    ricerca = leggi_json(f"output/{a.video}/ricerca.json")
    print(f"Controllo qualità · copione · {a.video} · tentativo {a.tentativo}")

    esito = controlla(copione, ricerca)
    applicate, fallite = applica(copione, esito.get("correzioni", []))
    voti = esito.get("voti", {})
    gravi = list(esito.get("problemi_gravi", []))
    if fallite:
        gravi += [f"correzione non applicabile: {c.get('vecchia', '')[:80]} -> {c.get('nuova', '')[:80]}" for c in fallite]
    if voti and min(voti.values()) < 6:
        gravi.append(f"voti troppo bassi: {voti}")

    testo_totale = " ".join(s["testo"] for s in copione["scene"])
    copione["parole"] = len(testo_totale.split())
    copione["caratteri"] = len(testo_totale)
    copione["minuti"] = round(copione["parole"] / 125, 1)
    stato = "approvato" if not gravi else "da_riscrivere"
    copione["approvato"] = stato == "approvato"
    copione["controllo_qualita"] = {"esito": stato, "voti": voti, "correzioni_applicate": len(applicate)}
    scrivi_json(f"output/{a.video}/copione.json", copione)
    scrivi_json(f"output/{a.video}/controllo_copione.json", {
        "video": a.video, "tentativo": a.tentativo, "esito": stato, "voti": voti, "giudizio": esito.get("giudizio"),
        "correzioni_applicate": applicate, "problemi_gravi": gravi})

    print(f"  voti: {voti}")
    print(f"  correzioni applicate: {len(applicate)}")
    for c in applicate:
        print(f"   - [{c.get('dove')}] {c.get('motivo', '')[:100]}")
        print(f"     prima: {c.get('vecchia', '')[:140]}")
        print(f"     dopo:  {c.get('nuova', '')[:140]}")
    for g in gravi:
        print(f"  PROBLEMA: {g[:200]}")
    print(f"  giudizio: {esito.get('giudizio', '')}")
    print(f"  ESITO: {stato}")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write(f"esito={stato}\n")


if __name__ == "__main__":
    main()
