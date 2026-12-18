"""YtB.Vid. -AI — Regista.

Dal copione approvato (output/<video>/copione.json) decide cosa si vede in ogni momento:
  output/<video>/regia.json -> per ogni scena le riprese, con
      fonte: pixabay_video | pixabay_foto | wikimedia | grafica
      cerca: parole per l'Archivista (inglese per Pixabay, termini da Commons per Wikimedia)
      da_frase: le prime parole della frase su cui parte la ripresa (il Montatore la aggancia ai tempi della voce)
      grafica: per le grafiche, cosa disegnare (tipo + testo)
Lo stesso formato che usa l'Archivista.

Uso:
  python agenti/regista.py --video venezia_tronchi
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from comune import chiedi_ai, estrai_json, leggi_json, scrivi_json  # noqa: E402

FONTI = ("pixabay_video", "pixabay_foto", "wikimedia", "grafica")
PAROLE_PER_RIPRESA = 22  # circa 9 secondi di voce: ritmo da documentario YouTube

ISTRUZIONI = """Sei il Regista di YtB.Vid. -AI, documentari YouTube su grandi opere e ingegneria.
Decidi cosa si vede in ogni momento perche' lo spettatore non si annoi mai: cambia immagine ogni 6-12 secondi,
alterna riprese reali, archivio storico e grafiche. Ogni immagine deve mostrare ESATTAMENTE cio' di cui parla la voce
in quel momento; se non esiste un filmato vero di quella cosa, usa una grafica.
Fonti:
- pixabay_video: filmati stock reali (luoghi, acqua, cantieri, natura). "cerca" in INGLESE, 2-3 parole concrete
  (es. "venice canal", "pile driving", "lagoon aerial"). Mai concetti astratti.
- pixabay_foto: foto stock, stesse regole.
- wikimedia: foto storiche, dipinti, incisioni, mappe, foto di monumenti precisi. "cerca" breve (2-4 parole) con
  nomi propri come su Wikimedia Commons (es. "Santa Maria della Salute", "Jacopo de Barbari map").
- grafica: numeri grandi, schemi, sezioni, mappe animate, confronti. Le disegna il Montatore: descrivile con
  {"tipo":"numero|schema|mappa|confronto|titolo|linea_tempo","testo":"testo esatto sullo schermo, breve"}.
Niente volti generati di persone reali. Rispondi solo con JSON valido."""


def quante_riprese(testo):
    return max(3, round(len(testo.split()) / PAROLE_PER_RIPRESA))


def dirigi(copione):
    scene = [{"id": s["id"], "testo": s["testo"], "riprese_da_fare": quante_riprese(s["testo"]),
              "idee_sceneggiatore": s.get("immagini", [])} for s in copione["scene"]]
    richiesta = f"""Video: {copione.get('titolo_lavoro')}
Scene del copione (testo letto dalla voce):
{json.dumps(scene, ensure_ascii=False)}

Per ogni scena crea esattamente "riprese_da_fare" riprese, nell'ordine in cui la voce parla.
"da_frase" = le prime 4-6 parole ESATTE della frase del copione su cui la ripresa compare (copiate dal testo).
La prima ripresa di ogni scena ha da_frase = inizio della scena. Usa almeno un terzo di grafiche dove ci sono numeri
o spiegazioni tecniche; il resto riprese reali o d'archivio.
Formato:
{{"scene":[{{"id":"01-gancio","riprese":[{{"id":"s1r1","fonte":"pixabay_video","cerca":"","descrizione":"",
"da_frase":"","grafica":null}}]}}]}}
Per le grafiche: "cerca" vuoto e "grafica" valorizzato."""
    testo, _ = chiedi_ai(ISTRUZIONI, richiesta, max_token=16000)
    return estrai_json(testo)


def normalizza(regia, copione, video):
    """Controlli e correzioni automatiche: id unici, fonti valide, da_frase presente nel testo."""
    testi = {s["id"]: re.sub(r"\s+", " ", s["testo"]).lower() for s in copione["scene"]}
    problemi = []
    uscita = []
    n = 0
    for scena in regia.get("scene", []):
        if scena.get("id") not in testi:
            problemi.append(f"scena sconosciuta {scena.get('id')}: ignorata")
            continue
        riprese = []
        for r in scena.get("riprese", []):
            n += 1
            r["id"] = f"r{n:03d}"
            if r.get("fonte") not in FONTI:
                r["fonte"] = "grafica"
            if r["fonte"] != "grafica" and not (r.get("cerca") or "").strip():
                r["fonte"] = "grafica"
            if r["fonte"] == "grafica" and not r.get("grafica"):
                r["grafica"] = {"tipo": "titolo", "testo": r.get("descrizione", "")[:60]}
            frase = re.sub(r"\s+", " ", (r.get("da_frase") or "")).lower().strip(" .,;:")
            if not frase or frase not in testi[scena["id"]]:
                r["da_frase_trovata"] = False
                problemi.append(f"{r['id']}: da_frase non trovata nel testo (il Montatore la distribuira' in modo uniforme)")
            else:
                r["da_frase_trovata"] = True
            riprese.append(r)
        uscita.append({"id": scena["id"], "riprese": riprese})
    mancanti = [s for s in testi if s not in [x["id"] for x in uscita]]
    problemi += [f"scena senza regia: {s}" for s in mancanti]
    return {"video": video, "nota": "Generata dal Regista. fonte: pixabay_video | pixabay_foto | wikimedia | grafica "
                                    "(le grafiche le disegna il Montatore, l'Archivista le salta).",
            "scene": uscita}, problemi


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    a = p.parse_args()
    copione = leggi_json(f"output/{a.video}/copione.json")
    if not copione.get("approvato"):
        sys.exit("Il copione non e' approvato dal Controllo qualità: il Regista non parte")
    print(f"Regista · {a.video} · {len(copione['scene'])} scene, {copione.get('parole')} parole")
    regia, problemi = normalizza(dirigi(copione), copione, a.video)
    if any(x.startswith("scena senza regia") for x in problemi):
        print("  scene mancanti, rifaccio una volta")
        regia, problemi = normalizza(dirigi(copione), copione, a.video)
        if any(x.startswith("scena senza regia") for x in problemi):
            sys.exit("ERRORE: il Regista non ha coperto tutte le scene: " + "; ".join(problemi))
    scrivi_json(f"output/{a.video}/regia.json", regia)
    tutte = [r for s in regia["scene"] for r in s["riprese"]]
    conta = {f: sum(r["fonte"] == f for r in tutte) for f in FONTI}
    print(f"  {len(tutte)} riprese: {conta}")
    for s in regia["scene"]:
        print(f"  {s['id']}: " + " | ".join(f"{r['fonte'][:4]}:{(r.get('cerca') or r['grafica']['testo'])[:28]}" for r in s["riprese"]))
    for x in problemi:
        print(f"  nota: {x}")


if __name__ == "__main__":
    main()
