"""YtB.Vid. -AI Researcher — il Ricercatore.

Due compiti:

  trend   Cerca su YouTube (dati veri, YouTube Data API) i video degli ultimi N giorni della nicchia,
          misura quanto ognuno ha superato il proprio canale (visualizzazioni / iscritti) e passa
          i video "anomali" a Claude, che estrae lo schema e propone 5 idee ORIGINALI.
          -> output/_ricerca/trend_<data>.json

  fonti   Su un'idea scelta, Claude cerca sul web e restituisce fatti con fonte,
          contraddizioni tra fonti e cose da verificare.
          -> output/<video>/ricerca.json

Chiavi: YOUTUBE_API_KEY (Secrets). L'AI e' GitHub Models (gratis, nessuna chiave); con AI_FORNITORE=anthropic
usa Claude con ricerca web (ANTHROPIC_API_KEY). Con GitHub Models le fonti vengono da Wikipedia (it + en).

Uso:
  python agenti/ricercatore.py trend
  python agenti/ricercatore.py fonti --video acquedotto_vergine --idea "L'Acqua Vergine, l'acquedotto romano ancora in funzione"
"""

import argparse
import datetime as dt
import os
import sys
import time

import requests

from comune import FORNITORE, chiedi_ai, estrai_json, leggi_json, scrivi_json

YT = "https://www.googleapis.com/youtube/v3"


# ---------------- YouTube ----------------
def yt(risorsa, **parametri):
    chiave = os.environ.get("YOUTUBE_API_KEY")
    if not chiave:
        sys.exit("Manca YOUTUBE_API_KEY nei Secrets")
    for tentativo in range(3):
        r = requests.get(f"{YT}/{risorsa}", params={**parametri, "key": chiave}, timeout=60)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (500, 503):
            time.sleep(5 * (tentativo + 1))
            continue
        sys.exit(f"ERRORE YouTube {r.status_code}: {r.text[:300]}")
    sys.exit("ERRORE: YouTube non risponde")


def durata_secondi(iso):
    """PT1H2M3S -> secondi."""
    import re
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def raccogli_video(canale):
    dopo = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=canale["giorni_trend"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = []
    for q in canale["ricerche_trend"]:
        risposta = yt("search", part="id", q=q, type="video", order="viewCount", maxResults=25,
                      publishedAfter=dopo, regionCode=canale["regione"], relevanceLanguage=canale["lingua"],
                      videoDuration="medium")  # 4-20 minuti: formato lungo
        ids += [x["id"]["videoId"] for x in risposta.get("items", [])]
    ids = list(dict.fromkeys(ids))
    print(f"  {len(ids)} video trovati con {len(canale['ricerche_trend'])} ricerche")

    video = []
    for i in range(0, len(ids), 50):
        risposta = yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))
        video += risposta.get("items", [])

    canali_ids = list({v["snippet"]["channelId"] for v in video})
    iscritti = {}
    for i in range(0, len(canali_ids), 50):
        risposta = yt("channels", part="statistics", id=",".join(canali_ids[i:i + 50]))
        for c in risposta.get("items", []):
            st = c.get("statistics", {})
            iscritti[c["id"]] = 0 if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0))

    righe = []
    for v in video:
        st, sn = v.get("statistics", {}), v["snippet"]
        viste = int(st.get("viewCount", 0))
        isc = iscritti.get(sn["channelId"], 0)
        righe.append({
            "id": v["id"], "url": f"https://www.youtube.com/watch?v={v['id']}",
            "titolo": sn["title"], "canale": sn["channelTitle"], "pubblicato": sn["publishedAt"][:10],
            "durata_min": round(durata_secondi(v["contentDetails"].get("duration")) / 60, 1),
            "visualizzazioni": viste, "like": int(st.get("likeCount", 0)), "commenti": int(st.get("commentCount", 0)),
            "iscritti_canale": isc, "anomalia": round(viste / isc, 1) if isc else None,
            "lingua": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"),
        })
    return righe


def trend(canale, senza_ai=False):
    print("Ricercatore · trend")
    tutti = raccogli_video(canale)
    anomali = [v for v in tutti if v["visualizzazioni"] >= canale["minimo_visualizzazioni"]
               and v["anomalia"] and v["anomalia"] >= canale["soglia_anomalia"]]
    anomali.sort(key=lambda v: v["anomalia"], reverse=True)
    print(f"  {len(anomali)} video anomali (almeno {canale['soglia_anomalia']}x gli iscritti, "
          f"almeno {canale['minimo_visualizzazioni']} visualizzazioni)")
    campione = anomali[:25] or sorted(tutti, key=lambda v: v["visualizzazioni"], reverse=True)[:15]
    if senza_ai:
        oggi = dt.date.today().isoformat()
        scrivi_json(f"output/_ricerca/dati_youtube_{oggi}.json", {"data": oggi, "video_analizzati": len(tutti), "video_anomali": anomali})
        for v in anomali[:10]:
            print(f"  {v['anomalia']}x · {v['visualizzazioni']:,} viste · {v['canale']} · {v['titolo'][:70]}")
        return

    istruzioni = (
        "Sei il Ricercatore di YtB.Vid. -AI, un canale YouTube italiano di documentari. "
        "Analizzi dati reali di YouTube e proponi idee originali. Non copi mai titoli o contenuti: "
        "estrai il TIPO di domanda, di gancio e di struttura che funziona. Rispondi solo con JSON valido."
    )
    richiesta = f"""Nicchia del canale: {canale['nicchia']}
Serie del canale: {', '.join(canale['serie'])}
Struttura fissa dei nostri video: {' | '.join(canale['struttura_video'])}
Regole: {' | '.join(canale['regole'])}

Video reali degli ultimi {canale['giorni_trend']} giorni, ordinati per "anomalia" (visualizzazioni divise per iscritti del canale):
{json_compatto(campione)}

Compito:
1. Estrai 3-5 schemi che spiegano perché questi video sono andati oltre il loro canale (tipo di domanda, gancio, tema, durata, formula del titolo).
2. Proponi 5 idee NUOVE per il nostro canale: argomenti diversi da quelli già trattati nei video sopra, adatti alle nostre serie, preferibilmente con un legame con l'Italia, evergreen (validi anche tra 3 anni), realizzabili con foto d'archivio libere, filmati stock e grafiche.
3. Per ogni idea indica quale schema usa e quale video della lista la ispira (solo come tipo, non come contenuto), e un rischio (argomento già coperto, poche immagini libere, fatti difficili da verificare...).

Formato:
{{"schemi":[{{"nome":"","spiegazione":"","esempi":["id video"]}}],
 "idee":[{{"titolo_lavoro":"","serie":"","domanda_gancio":"","perche_funziona":"","schema":"","ispirato_da":["id video"],"legame_italia":"","rischio":"","punteggio":1}}]}}
"punteggio" da 1 a 10 = potenziale secondo i dati."""
    testo, _ = chiedi_ai(istruzioni, richiesta, max_token=3500)
    analisi = estrai_json(testo)
    oggi = dt.date.today().isoformat()
    scrivi_json(f"output/_ricerca/trend_{oggi}.json", {
        "data": oggi, "parametri": {k: canale[k] for k in ("ricerche_trend", "giorni_trend", "minimo_visualizzazioni", "soglia_anomalia")},
        "video_analizzati": len(tutti), "video_anomali": anomali, **analisi,
    })
    for i, idea in enumerate(sorted(analisi.get("idee", []), key=lambda x: -x.get("punteggio", 0)), 1):
        print(f"  {i}. [{idea.get('punteggio')}] {idea.get('titolo_lavoro')}")


WIKI_UA = {"User-Agent": "YtBVid-AI/1.0 (https://github.com/rroki130697-dotcom/fabbrica-video)"}


def wikipedia(cerca, lingua, quante=2, caratteri=5500):
    api = f"https://{lingua}.wikipedia.org/w/api.php"
    r = requests.get(api, params={"action": "query", "list": "search", "srsearch": cerca, "srlimit": quante,
                                  "format": "json"}, headers=WIKI_UA, timeout=60).json()
    pagine = []
    for risultato in r.get("query", {}).get("search", []):
        titolo = risultato["title"]
        d = requests.get(api, params={"action": "query", "prop": "extracts|extlinks|info", "explaintext": 1,
                                      "exlimit": 1, "ellimit": 30, "inprop": "url", "titles": titolo, "format": "json"},
                         headers=WIKI_UA, timeout=60).json()
        pg = next(iter(d.get("query", {}).get("pages", {}).values()), {})
        testo = (pg.get("extract") or "").strip()
        if len(testo) < 300:
            continue
        link_esterni = [x.get("*") or x.get("url") for x in pg.get("extlinks", []) if (x.get("*") or x.get("url", "")).startswith("http")]
        pagine.append({"titolo": f"Wikipedia ({lingua}): {titolo}", "url": pg.get("fullurl", f"https://{lingua}.wikipedia.org/wiki/{titolo}"),
                       "testo": testo[:caratteri], "fonti_citate_da_wikipedia": link_esterni[:15]})
    return pagine


def fonti(canale, video, idea, cerca=None):
    print(f"Ricercatore · fonti · {video}")
    istruzioni = (
        "Sei il Ricercatore di YtB.Vid. -AI. Raccogli fatti verificabili per un documentario. "
        "Usi la ricerca web e preferisci fonti primarie o autorevoli (enti pubblici, aziende che gestiscono l'opera, "
        "università, musei, enciclopedie, giornali seri). Ogni fatto ha il numero della sua fonte. "
        "Se due fonti non sono d'accordo, lo dici. Non inventi nulla. Rispondi solo con JSON valido."
    )
    richiesta = f"""Argomento del video: {idea}
Nicchia: {canale['nicchia']}
Struttura del video: {' | '.join(canale['struttura_video'])}

Raccogli:
- la storia in ordine di tempo;
- i numeri che sorprendono (dimensioni, costi, tempi, quantità), con unità di misura;
- un "luogo comune sbagliato" sull'argomento e la verità, per la parte 2 del video;
- il colpo di scena: un fallimento, un errore, un costo o un dettaglio poco noto;
- il legame con l'Italia di oggi;
- le contraddizioni tra fonti e ciò che non hai potuto verificare;
- idee per immagini d'archivio libere (Wikimedia Commons: incisioni, mappe, ritratti, foto storiche).

Formato:
{{"sintesi":"",
 "cronologia":[{{"quando":"","fatto":"","fonti":[1]}}],
 "numeri":[{{"dato":"","fonti":[1]}}],
 "luogo_comune":{{"cosa_si_crede":"","verita":"","fonti":[1]}},
 "colpo_di_scena":{{"fatto":"","fonti":[1]}},
 "italia_oggi":[{{"fatto":"","fonti":[1]}}],
 "contraddizioni":[{{"tema":"","versioni":["",""],"fonti":[1,2]}}],
 "da_verificare":[""],
 "immagini_archivio":[""],
 "fonti":[{{"n":1,"titolo":"","url":""}}]}}"""
    if FORNITORE == "anthropic":
        testo, pagine = chiedi_ai(istruzioni, richiesta, ricerca_web=True, max_token=12000)
    else:
        termine = cerca or idea
        materiale = wikipedia(termine, "it") + wikipedia(termine, "en", quante=1)
        if not materiale:
            sys.exit(f"Nessuna pagina Wikipedia trovata per \"{termine}\": prova con --cerca e un termine piu' semplice")
        print(f"  lette {len(materiale)} pagine Wikipedia: " + ", ".join(m["titolo"] for m in materiale))
        testi = "\n\n".join(f"[FONTE {i}] {m['titolo']} - {m['url']}\n{m['testo']}" for i, m in enumerate(materiale, 1))
        richiesta += f"""

Usa SOLO i testi qui sotto. Ogni fatto deve citare il numero [FONTE n] da cui viene.
Nell'elenco "fonti" metti esattamente queste pagine con lo stesso numero. Se un dato non c'e' nei testi, non inventarlo:
mettilo in "da_verificare".

{testi}"""
        testo, _ = chiedi_ai(istruzioni, richiesta, max_token=3500)
        pagine = [{"titolo": m["titolo"], "url": m["url"]} for m in materiale]
    ricerca = estrai_json(testo)
    if FORNITORE != "anthropic":
        ricerca["approfondimenti_da_wikipedia"] = sorted({u for m in materiale for u in m["fonti_citate_da_wikipedia"]})[:30]
    # controllo: ogni fonte citata deve essere una pagina davvero letta
    lette = {p["url"] for p in pagine}
    for f in ricerca.get("fonti", []):
        f["letta_dal_ricercatore"] = f.get("url") in lette
    non_lette = [f["url"] for f in ricerca.get("fonti", []) if not f["letta_dal_ricercatore"]]
    if non_lette:
        print(f"  attenzione: {len(non_lette)} fonti citate non risultano tra le pagine lette: vanno controllate")
    scrivi_json(f"output/{video}/ricerca.json", {"video": video, "idea": idea, **ricerca, "pagine_lette": pagine})
    print(f"  {len(ricerca.get('cronologia', []))} eventi, {len(ricerca.get('numeri', []))} numeri, "
          f"{len(ricerca.get('fonti', []))} fonti, {len(ricerca.get('contraddizioni', []))} contraddizioni")


def json_compatto(righe):
    import json
    return json.dumps([{k: v[k] for k in ("id", "titolo", "canale", "pubblicato", "durata_min",
                                          "visualizzazioni", "iscritti_canale", "anomalia")} for v in righe],
                      ensure_ascii=False)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("compito", choices=["trend", "fonti"])
    p.add_argument("--video", help="nome del video (per 'fonti')")
    p.add_argument("--idea", help="argomento del video (per 'fonti')")
    p.add_argument("--cerca", help="termine da cercare su Wikipedia (per 'fonti'), es. 'Acquedotto Vergine'")
    p.add_argument("--canale", default="config/canale.json")
    p.add_argument("--senza-ai", action="store_true", help="solo i dati di YouTube, senza Claude")
    a = p.parse_args()
    canale = leggi_json(a.canale)
    if a.compito == "trend":
        trend(canale, a.senza_ai)
    else:
        if not a.video or not a.idea:
            sys.exit("Per 'fonti' servono --video e --idea")
        fonti(canale, a.video, a.idea, a.cerca)


if __name__ == "__main__":
    main()
