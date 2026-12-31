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
from comune import chiedi_json, leggi_json, scrivi_json  # noqa: E402

FONTI = ("pixabay_video", "pixabay_foto", "wikimedia", "ricostruzione", "grafica")
UMORI = ("mistero", "tensione", "meraviglia", "epico", "calmo")
PAROLE_PER_RIPRESA = 14  # circa 5-6 secondi di voce: ritmo dei documentari YouTube che trattengono il pubblico

ISTRUZIONI = """Sei un regista da Oscar che firma documentari YouTube da milioni di visualizzazioni su grandi opere
e ingegneria. Pensi per inquadrature, come al cinema, e lo spettatore non deve mai annoiarsi.
Regole:
- Uno stacco ogni 4-7 secondi. Alterna i tipi di inquadratura: PANORAMICA (aerea, città, paesaggio),
  DETTAGLIO (mani, materiali, acqua, legno), ARCHIVIO (dipinti, mappe, incisioni, foto d'epoca),
  RICOSTRUZIONE (com'era o come si costruiva: immagine generata), GRAFICA (numeri, schemi, confronti).
  Mai due inquadrature dello stesso tipo e soggetto una dopo l'altra. Mai la stessa ricerca due volte nel video.
- Ogni immagine mostra ESATTAMENTE cio' che dice la voce in quel momento. Se e' storia senza foto, usa
  "ricostruzione" o "wikimedia" (dipinti e incisioni d'epoca), non un filmato moderno qualunque.
- Il gancio (prima scena) deve avere le immagini piu' forti del video.
Fonti:
- pixabay_video / pixabay_foto: riprese reali moderne. "cerca" in INGLESE, 2-3 parole concrete e visive
  ("venice canal aerial", "wooden piles water", "lagoon sunset"). Mai concetti astratti.
- wikimedia: dipinti, incisioni, mappe, foto storiche, monumenti precisi. "cerca" 2-4 parole con nomi propri
  come su Wikimedia Commons ("Canaletto Grand Canal", "Jacopo de Barbari map", "Santa Maria della Salute").
- ricostruzione: scena storica che nessuna foto puo' mostrare. "prompt" in inglese, descrizione visiva precisa e
  fedele alla storia, stile fotografico cinematografico realistico, luce naturale, 16:9, niente testo.
- grafica: numeri grandi, confronti, schemi, mappe, linee del tempo. La disegna il Montatore:
  {"tipo":"numero|schema|mappa|confronto|linea_tempo","testo":"testo breve sullo schermo"}.
Per pixabay e wikimedia dai sempre 2 "alternative" (altre ricerche, anche con fonte diversa) nel caso la prima
non dia immagini all'altezza. Niente volti generati di persone reali. Rispondi solo con JSON valido."""


MOTION = """
STILE DOCUMENTARIO "TAVOLO" (obbligatorio): il video e' un unico tavolo scuro con la mappa vera del luogo e la camera
scivola senza tagli tra gli elementi. OGNI ripresa ha "motion" con UNO di questi tipi, scelto per cio' che dice la voce:
- {"tipo":"foto","etichette":[{"testo":"max 3 parole"}]}: persone, monumenti, opere, luoghi, materiali. Serve una fonte
  wikimedia o pixabay con "cerca". 0-2 etichette che nominano cosa si vede (es. "Cupola - 21 m", "Canaletto").
- {"tipo":"anno","anno":"1631","citta":[{"nome":"Venezia","lon":12.335,"lat":45.437}]}: la voce dice una data legata a un luogo.
- {"tipo":"collegamenti","citta":[{"nome":"...","lon":0,"lat":0}, ...]}: 2-5 luoghi legati (rotte, provenienze, isole).
- {"tipo":"numero","valore":100000,"prefisso":"","suffisso":"","etichetta":"max 4 parole"}: un numero chiave detto dalla voce.
- {"tipo":"documento","intestazione":"max 4 parole","titolo":"max 6 parole","testo":"1-2 frasi dette dalla voce",
   "evidenzia":"2-4 parole ESATTE di testo da cerchiare in rosso"}: un fatto chiave, una scoperta, una legge.
- {"tipo":"frase","testo":"max 5 parole"}: solo una domanda secca o un colpo di scena ("Risposta sbagliata."); al massimo una per scena.
- {"tipo":"grafico","punti":[[1900,10],[1950,20]],"etichetta":"..."}: solo se la voce dice una crescita o un calo con numeri.
Regole del tavolo: almeno meta' delle riprese sono foto; mai due tipi uguali di fila (le foto si', se soggetti diversi);
coordinate reali in gradi decimali; anni e numeri devono comparire nel testo della scena (anche scritti in lettere).
Nel JSON i numeri si scrivono senza punti delle migliaia e con il punto per i decimali (270000000, 46.27).
Per i tipi diversi da "foto": "fonte":"grafica" e "cerca" vuoto.
Regole di leggibilita' (fondamentali, stile documentario Netflix):
1. Un'idea per frase della voce: ogni ripresa ha UN solo protagonista sullo schermo (una foto, un numero, un documento).
2. Ogni parola compare a schermo una volta sola: se un concetto lo mostra un documento non lo ripeti come testo, e
   le scritte NON copiano la frase della voce (niente sottotitolo duplicato): solo 1-4 parole chiave.
3. Meno e' meglio: niente etichette, timbri o scritte decorative che non aggiungono informazione.
4. Le parole di "etichetta", "evidenzia" e i numeri devono essere dette dalla voce DENTRO quella ripresa: il colpo visivo
   (cerchio rosso, numero che arriva, etichetta) cade proprio su quella parola.
Aggiungi in cima al JSON "luogo":{"nome":"...","lon":0,"lat":0} = il luogo principale del video."""
TIPI_MOTION = ("foto", "anno", "collegamenti", "numero", "documento", "frase", "grafico")



def numero_valore(v):
    """4.5 resta 4.5 (prima diventava 45); "270.000.000" -> 270000000; "4,47" -> 4.47."""
    if isinstance(v, bool):
        raise ValueError("non e' un numero")
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace(" ", "")
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", t):  # punti delle migliaia all'italiana
        t = t.replace(".", "")
    return float(t.replace(",", "."))

def stile_motion():
    return leggi_json("config/canale.json").get("stile_video", "motion") == "motion"


def quante_riprese(testo):
    return max(3, round(len(testo.split()) / PAROLE_PER_RIPRESA))


def istruzioni_attive():
    """Senza ricostruzioni AI (scelta a costo zero) il Regista non le usa: per la storia punta su dipinti,
    incisioni, mappe e foto d'epoca di Wikimedia, che sono gratis e spesso spettacolari."""
    if leggi_json("config/canale.json").get("ricostruzioni_ai"):
        return ISTRUZIONI
    testo = ISTRUZIONI.replace("RICOSTRUZIONE (com'era o come si costruiva: immagine generata),", "")
    testo = testo.replace('"ricostruzione" o "wikimedia" (dipinti e incisioni d\'epoca)',
                          '"wikimedia" (dipinti di Canaletto, Guardi, Bellotto, incisioni, mappe e foto d\'epoca)')
    testo = testo + (MOTION if stile_motion() else "")
    return testo + (
        "\nIMPORTANTE: le ricostruzioni generate NON sono disponibili. Non usare mai la fonte \"ricostruzione\".\n"
        "Per le scene storiche usa wikimedia con nomi di artisti, opere, mappe o luoghi precisi, e dai sempre\n"
        "alternative wikimedia diverse (altro artista, altra opera, mappa d'epoca).")


def dirigi(copione):
    scene = [{"id": s["id"], "testo": s["testo"], "riprese_da_fare": quante_riprese(s["testo"]),
              "idee_sceneggiatore": s.get("immagini", [])} for s in copione["scene"]]
    richiesta = f"""Video: {copione.get('titolo_lavoro')}
Scene del copione (testo letto dalla voce):
{json.dumps(scene, ensure_ascii=False)}

Per ogni scena crea esattamente "riprese_da_fare" riprese, nell'ordine in cui la voce parla.
"da_frase" = le prime 4-6 parole ESATTE della frase del copione su cui la ripresa compare (copiate dal testo).
La prima ripresa di ogni scena ha da_frase = inizio della scena.
Per ogni scena indica anche "capitolo" (titolo breve, 2-4 parole, mostrato a schermo) e "musica"
(uno fra: mistero, tensione, meraviglia, epico, calmo).
Formato:
{{"scene":[{{"id":"01-gancio","capitolo":"","musica":"mistero","riprese":[{{"id":"s1r1","inquadratura":"PANORAMICA",
"fonte":"pixabay_video","cerca":"","alternative":[{{"fonte":"wikimedia","cerca":""}},{{"fonte":"pixabay_foto","cerca":""}}],
"prompt":null,"descrizione":"","da_frase":"","grafica":null,"motion":{{"tipo":"foto","etichette":[]}}}}]}}]}}
Per le grafiche: "cerca" vuoto e "grafica" valorizzato.""" + ("""
Stile tavolo: aggiungi in cima "luogo":{{"nome":"","lon":0,"lat":0}} e compila "motion" in ogni ripresa.""" if stile_motion() else "")
    # copioni lunghi = molte riprese: con 16000 token (ragionamento compreso) la risposta veniva tagliata
    return chiedi_json(istruzioni_attive(), richiesta, max_token=48000)


def normalizza(regia, copione, video):
    """Controlli e correzioni automatiche: id unici, fonti valide, da_frase presente nel testo."""
    testi = {s["id"]: re.sub(r"\s+", " ", s["testo"]).lower() for s in copione["scene"]}
    problemi = []
    uscita = []
    viste = set()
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
            if r["fonte"] == "ricostruzione" and not leggi_json("config/canale.json").get("ricostruzioni_ai"):
                alt = next((x for x in r.get("alternative", []) if x.get("cerca")), None)
                r["fonte"], r["cerca"] = (alt.get("fonte", "wikimedia"), alt["cerca"]) if alt else ("grafica", "")
            if r["fonte"] == "ricostruzione" and not (r.get("prompt") or "").strip():
                r["fonte"] = "grafica"
            if r["fonte"] not in ("grafica", "ricostruzione") and not (r.get("cerca") or "").strip():
                r["fonte"] = "grafica"
            chiave = (r.get("cerca") or "").lower().strip()
            if chiave and chiave in viste:
                problemi.append(f"{r['id']}: ricerca ripetuta \"{chiave}\" -> uso l'alternativa")
                alt = next((x for x in r.get("alternative", []) if (x.get("cerca") or "").lower() not in viste), None)
                if alt:
                    r["fonte"], r["cerca"] = alt.get("fonte", r["fonte"]), alt["cerca"]
                    chiave = r["cerca"].lower()
            viste.add(chiave)
            if r["fonte"] == "grafica" and not r.get("grafica"):
                r["grafica"] = {"tipo": "titolo", "testo": r.get("descrizione", "")[:60]}
            mo = r.get("motion") if isinstance(r.get("motion"), dict) else {}
            if mo.get("tipo") not in TIPI_MOTION:
                mo = {"tipo": "foto" if r["fonte"] != "grafica" else "frase"}
            if mo["tipo"] == "foto" and r["fonte"] == "grafica":
                mo = {"tipo": "frase", "testo": " ".join(((r.get("grafica") or {}).get("testo") or r.get("descrizione", "")).split()[:5])}
            if mo["tipo"] in ("anno", "collegamenti"):
                citta = [c for c in mo.get("citta", []) if isinstance(c.get("lon"), (int, float)) and isinstance(c.get("lat"), (int, float))
                         and -180 <= c["lon"] <= 180 and -90 <= c["lat"] <= 90 and c.get("nome")]
                if not citta:
                    mo = {"tipo": "frase", "testo": str(mo.get("anno") or r.get("descrizione", "")[:40])}
                    problemi.append(f"{r['id']}: mappa senza coordinate valide -> frase")
                else:
                    mo["citta"] = citta
            if mo["tipo"] == "numero":
                try:
                    mo["valore"] = numero_valore(mo.get("valore"))
                except ValueError:
                    mo = {"tipo": "frase", "testo": mo.get("etichetta") or ""}
                if mo.get("tipo") == "numero" and mo.get("valore") == 0:
                    mo = {"tipo": "frase", "testo": " ".join(str(mo.get("etichetta") or "zero").split()[:5])}  # contare fino a 0 non dice niente
            if mo["tipo"] != "foto":
                r["fonte"], r["cerca"] = "grafica", ""
            r["motion"] = mo
            frase = re.sub(r"\s+", " ", (r.get("da_frase") or "")).lower().strip(" .,;:")
            if not frase or frase not in testi[scena["id"]]:
                r["da_frase_trovata"] = False
                problemi.append(f"{r['id']}: da_frase non trovata nel testo (il Montatore la distribuira' in modo uniforme)")
            else:
                r["da_frase_trovata"] = True
            riprese.append(r)
        uscita.append({"id": scena["id"], "capitolo": scena.get("capitolo", ""),
                       "musica": scena.get("musica") if scena.get("musica") in UMORI else "meraviglia",
                       "riprese": riprese})
    mancanti = [s for s in testi if s not in [x["id"] for x in uscita]]
    problemi += [f"scena senza regia: {s}" for s in mancanti]
    luogo = regia.get("luogo") if isinstance(regia.get("luogo"), dict) else None
    if luogo and not all(isinstance(luogo.get(k), (int, float)) for k in ("lon", "lat")):
        luogo = None
    return {"video": video, "stile": "motion" if stile_motion() else "classico", "luogo": luogo, "nota": "Generata dal Regista. fonte: pixabay_video | pixabay_foto | wikimedia | grafica "
                                    "(le grafiche le disegna il Montatore, l'Archivista le salta).",
            "titolo": copione.get("titolo_lavoro", ""), "scene": uscita}, problemi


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
        print(f"  {s['id']}: " + " | ".join(f"{r['fonte'][:4]}:{(r.get('cerca') or (r.get('grafica') or {}).get('testo') or r.get('prompt') or '')[:28]}" for r in s["riprese"]))
    for x in problemi:
        print(f"  nota: {x}")


if __name__ == "__main__":
    main()
