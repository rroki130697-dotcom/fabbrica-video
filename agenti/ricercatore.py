"""YtB.Vid. -AI Researcher — il Ricercatore.

Due compiti:

  trend   Cerca su YouTube (dati veri, YouTube Data API) i video degli ultimi N giorni della nicchia,
          misura quanto ognuno ha superato il proprio canale (visualizzazioni / iscritti) e passa
          i video "anomali" a Claude, che estrae lo schema e propone 5 idee ORIGINALI.
          -> output/_ricerca/trend_<data>.json

  fonti   Su un'idea scelta, Claude cerca sul web e restituisce fatti con fonte,
          contraddizioni tra fonti e cose da verificare.
          -> output/<video>/ricerca.json

Chiavi: YOUTUBE_API_KEY (Secrets). L'AI e' Gemini, piano gratuito (GEMINI_API_KEY); con AI_FORNITORE=anthropic
usa Claude con ricerca web (ANTHROPIC_API_KEY). Con Gemini le fonti vengono da Wikipedia (it + en).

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
from urllib.parse import urlparse

from comune import FORNITORE, chiedi_ai, chiedi_gemini, estrai_json, leggi_json, scrivi_json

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

    discussioni = []
    for q in canale.get("ricerche_reddit", []):
        discussioni += reddit(q, quanti=6)
    visti = set()
    discussioni = [d for d in sorted(discussioni, key=lambda d: -d["voti"]) if not (d["url"] in visti or visti.add(d["url"]))][:30]
    print(f"  {len(discussioni)} discussioni Reddit raccolte")

    istruzioni = (
        "Sei il Ricercatore di YtB.Vid. -AI, un canale YouTube italiano di documentari. "
        "Analizzi dati reali di YouTube e di Reddit e proponi idee originali. Non copi mai titoli o contenuti: "
        "estrai il TIPO di domanda, di gancio e di struttura che funziona. Rispondi solo con JSON valido."
    )
    richiesta = f"""Nicchia del canale: {canale['nicchia']}
Serie del canale: {', '.join(canale['serie'])}
Struttura fissa dei nostri video: {' | '.join(canale['struttura_video'])}
Regole: {' | '.join(canale['regole'])}

Video reali degli ultimi {canale['giorni_trend']} giorni, ordinati per "anomalia" (visualizzazioni divise per iscritti del canale):
{json_compatto(campione)}

Discussioni Reddit dell'ultimo anno sugli stessi temi (cosa chiede e cosa discute la gente; voti = interesse):
{json_compatto(discussioni) if discussioni else "nessuna disponibile"}

Compito:
1. Estrai 3-5 schemi che spiegano perché questi video sono andati oltre il loro canale (tipo di domanda, gancio, tema, durata, formula del titolo).
2. Proponi 5 idee NUOVE per il nostro canale: argomenti diversi da quelli già trattati nei video sopra, adatti alle nostre serie, preferibilmente con un legame con l'Italia, evergreen (validi anche tra 3 anni), realizzabili con foto d'archivio libere, filmati stock e grafiche.
3. Se una domanda ricorre su Reddit ed e' poco coperta su YouTube, e' un'occasione: segnalala in "reddit_ispirazione".
4. Per ogni idea indica quale schema usa e quale video della lista la ispira (solo come tipo, non come contenuto), e un rischio (argomento già coperto, poche immagini libere, fatti difficili da verificare...).

Formato:
{{"schemi":[{{"nome":"","spiegazione":"","esempi":["id video"]}}],
 "idee":[{{"titolo_lavoro":"","serie":"","domanda_gancio":"","perche_funziona":"","schema":"","ispirato_da":["id video"],"legame_italia":"","reddit_ispirazione":"","rischio":"","punteggio":1}}]}}
"punteggio" da 1 a 10 = potenziale secondo i dati."""
    testo, _ = chiedi_ai(istruzioni, richiesta, max_token=8000)
    analisi = estrai_json(testo)
    oggi = dt.date.today().isoformat()
    scrivi_json(f"output/_ricerca/trend_{oggi}.json", {
        "data": oggi, "parametri": {k: canale[k] for k in ("ricerche_trend", "giorni_trend", "minimo_visualizzazioni", "soglia_anomalia")},
        "video_analizzati": len(tutti), "video_anomali": anomali, "discussioni_reddit": discussioni, **analisi,
    })
    for i, idea in enumerate(sorted(analisi.get("idee", []), key=lambda x: -x.get("punteggio", 0)), 1):
        print(f"  {i}. [{idea.get('punteggio')}] {idea.get('titolo_lavoro')}")


REDDIT_UA = {"User-Agent": "linux:ytbvid-ai-ricercatore:1.0 (by /u/ytbvid_ai)"}
_reddit_token = None


def _reddit_get(percorso, parametri):
    """Reddit: prima l'accesso pubblico; se Reddit lo rifiuta e ci sono REDDIT_CLIENT_ID/SECRET, usa l'app ufficiale."""
    global _reddit_token
    if _reddit_token is None:
        r = requests.get(f"https://www.reddit.com{percorso}.json", params={**parametri, "raw_json": 1},
                         headers=REDDIT_UA, timeout=60)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        cid, seg = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
        if not (cid and seg):
            raise RuntimeError(f"accesso pubblico rifiutato (HTTP {r.status_code}) e nessuna app Reddit nei Secrets")
        t = requests.post("https://www.reddit.com/api/v1/access_token", auth=(cid, seg),
                          data={"grant_type": "client_credentials"}, headers=REDDIT_UA, timeout=60)
        t.raise_for_status()
        _reddit_token = t.json()["access_token"]
    r = requests.get(f"https://oauth.reddit.com{percorso}", params={**parametri, "raw_json": 1},
                     headers={**REDDIT_UA, "Authorization": f"bearer {_reddit_token}"}, timeout=60)
    r.raise_for_status()
    return r.json()


def reddit(cerca, quanti=8, periodo="year", commenti=0):
    """Discussioni reali su Reddit: titolo, voti, commenti; con commenti>0 legge i commenti migliori dei primi post.
    Serve a capire cosa chiede e cosa sbaglia il pubblico, NON come fonte dei fatti."""
    try:
        dati = _reddit_get("/search", {"q": cerca, "sort": "top", "t": periodo, "limit": quanti, "type": "link"})
    except Exception as e:
        print(f"  Reddit non disponibile per \"{cerca}\": {e}")
        return []
    post = []
    for figlio in dati.get("data", {}).get("children", []):
        d = figlio.get("data", {})
        if d.get("over_18"):
            continue
        post.append({"titolo": d.get("title", ""), "subreddit": d.get("subreddit_name_prefixed", ""),
                     "voti": d.get("score", 0), "commenti": d.get("num_comments", 0),
                     "testo": (d.get("selftext") or "")[:400], "url": "https://www.reddit.com" + d.get("permalink", "")})
    for p in post[:commenti]:
        try:
            thread = _reddit_get(p["url"].replace("https://www.reddit.com", "").rstrip("/"), {"sort": "top", "limit": 8, "depth": 1})
            p["commenti_migliori"] = [c["data"].get("body", "")[:300] for c in thread[1]["data"]["children"]
                                      if c.get("kind") == "t1"][:5]
        except Exception as e:
            print(f"  commenti Reddit non letti: {e}")
    return post


def pubblico_da_google(argomento):
    """Reddit blocca l'accesso automatico: le discussioni pubbliche (Reddit e forum) si trovano con la ricerca Google di Gemini."""
    if FORNITORE == "anthropic":
        return None
    trovate = []
    try:
        testo = chiedi_gemini(
            "Sei il Ricercatore di YtB.Vid. -AI. Cerchi su Google discussioni pubbliche reali (Reddit prima di tutto, poi forum e Quora) "
            "e riporti solo cio' che trovi. Rispondi solo con JSON valido.",
            f"""Argomento: {argomento}
Cerca discussioni su Reddit (site:reddit.com) e forum, in italiano e in inglese, su questo argomento.
Riporta cosa chiede la gente, cosa crede di sbagliato, cosa la sorprende. Niente fatti inventati.
Formato: {{"discussioni":[{{"titolo":"","dove":"r/... o sito","url":""}}],
"domande":[""],"convinzioni_sbagliate":[""],"curiosita":[""]}}""",
            max_token=4000, cerca_google=True, fonti_trovate=trovate)
        risultato = estrai_json(testo)
    except SystemExit as e:
        print(f"  ricerca Google non disponibile: {e}")
        return None
    risultato["pagine_trovate_da_google"] = [t for t in trovate if "url" in t]
    risultato["ricerche_fatte"] = [t["ricerca"] for t in trovate if "ricerca" in t]
    print(f"  pubblico: {len(risultato['pagine_trovate_da_google'])} pagine trovate con Google, "
          f"{len(risultato.get('domande', []))} domande, {len(risultato.get('convinzioni_sbagliate', []))} convinzioni sbagliate")
    return risultato


# Fonti originali: i siti e i documenti che Wikipedia cita, letti direttamente
SALTA_DOMINI = ("viaf.org", "hathitrust.org", "geohack", "semanticscholar.org", "books.google", "jstor.org", "doi.org",
                "edcs.hist", "webcitation.org", "wikidata.org", "wikimedia.org", "wikipedia.org", "worldcat.org",
                "id.loc.gov", "d-nb.info", "openlibrary.org", "facebook.com", "twitter.com", "x.com", "youtube.com",
                "instagram.com", "isni.org", "sbn.it/opacsbn", "catalog.", "toolforge.org")
AUTOREVOLI = (".gov", ".gov.it", ".edu", ".ac.uk", "uni-", "unesco", "treccani", "britannica", "beniculturali", "cultura.gov",
              "sovraintendenza", "soprintendenza", "comune.", "regione.", "cnr.it", "istat.it", "museo", "museum", "archivio",
              "uchicago.edu", "acea", "senato.it", "camera.it", "europa.eu", "ingv.it", "ispra", "mit.gov")


def punteggio_fonte(url):
    u = url.lower()
    if any(d in u for d in SALTA_DOMINI):
        return -1
    return 3 * any(a in u for a in AUTOREVOLI) + (1 if u.endswith(".pdf") else 0) + (1 if "web.archive.org" not in u else 0)


def leggi_pagina(url, caratteri=5000):
    r = requests.get(url, headers=WIKI_UA, timeout=45)
    r.raise_for_status()
    if url.lower().endswith(".pdf") or "pdf" in r.headers.get("content-type", ""):
        import io
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(r.content))
        testo = "\n".join((pg.extract_text() or "") for pg in pdf.pages[:8])
        titolo = url.rsplit("/", 1)[-1]
    else:
        from bs4 import BeautifulSoup
        r.encoding = r.apparent_encoding or r.encoding
        zuppa = BeautifulSoup(r.text, "html.parser")
        for tag in zuppa(["script", "style", "nav", "header", "footer", "aside", "form"]):
            tag.decompose()
        titolo = (zuppa.title.string or url).strip() if zuppa.title else url
        testo = " ".join(zuppa.get_text(" ").split())
    return titolo[:120], testo[:caratteri]


def fonti_originali(link, termini, massimo=5):
    gruppi = [[w[:-1] for w in t.lower().replace("-", " ").split() if len(w) > 3] or [t.lower()] for t in termini]
    gruppi = [g for g in gruppi if len(g) > 1] or gruppi
    link = [l for l in link if urlparse(l).path.strip("/") not in ("", "index.html", "index.php", "it", "en")]
    candidati = sorted({l for l in link if punteggio_fonte(l) >= 0}, key=punteggio_fonte, reverse=True)
    lette = []
    for url in candidati[:massimo * 3]:
        if len(lette) >= massimo:
            break
        try:
            titolo, testo = leggi_pagina(url)
        except Exception as e:
            print(f"  non letta: {url[:80]} ({type(e).__name__})")
            continue
        if len(testo) < 500 or not any(all(w in testo.lower() for w in g) for g in gruppi):
            print(f"  scartata (fuori tema o vuota): {url[:80]}")
            continue
        lette.append({"titolo": f"Fonte originale: {titolo}", "url": url, "testo": testo})
        print(f"  letta fonte originale: {url[:90]}")
    return lette


WIKI_UA = {"User-Agent": "YtBVid-AI/1.0 (https://github.com/rroki130697-dotcom/fabbrica-video)"}


def wikipedia(cerca, lingua, quante=2, caratteri=5500):
    api = f"https://{lingua}.wikipedia.org/w/api.php"
    esatta = requests.get(api, params={"action": "query", "titles": cerca, "redirects": 1, "format": "json"},
                          headers=WIKI_UA, timeout=60).json()
    titoli = [pg["title"] for pg in esatta.get("query", {}).get("pages", {}).values() if "missing" not in pg]
    if not titoli:
        r = requests.get(api, params={"action": "query", "list": "search", "srsearch": cerca, "srlimit": quante,
                                      "format": "json"}, headers=WIKI_UA, timeout=60).json()
        titoli = [x["title"] for x in r.get("query", {}).get("search", [])][:1]
    pagine = []
    for titolo in titoli:
        d = requests.get(api, params={"action": "query", "prop": "extracts|extlinks|info|pageprops", "explaintext": 1,
                                      "exlimit": 1, "ellimit": 60, "inprop": "url", "titles": titolo, "format": "json"},
                         headers=WIKI_UA, timeout=60).json()
        pg = next(iter(d.get("query", {}).get("pages", {}).values()), {})
        testo = (pg.get("extract") or "").strip()
        if "disambiguation" in (pg.get("pageprops") or {}):
            continue
        parole = [w for w in cerca.lower().split() if len(w) > 3] or [cerca.lower()]
        inizio = (titolo + " " + testo[:1500]).lower()
        if len(testo) < 300 or not all(w[:-1] in inizio for w in parole):
            continue
        link_esterni = [x.get("*") or x.get("url") for x in pg.get("extlinks", []) if (x.get("*") or x.get("url", "")).startswith("http")]
        pagine.append({"titolo": f"Wikipedia ({lingua}): {titolo}", "url": pg.get("fullurl", f"https://{lingua}.wikipedia.org/wiki/{titolo}"),
                       "testo": testo[:caratteri], "fonti_citate_da_wikipedia": link_esterni[:40]})
    return pagine


def fonti(canale, video, idea, cerca=None):
    print(f"Ricercatore · fonti · {video}")
    istruzioni = (
        "Sei il Ricercatore di YtB.Vid. -AI. Raccogli fatti verificabili per un documentario. "
        "Preferisci fonti primarie o autorevoli (enti pubblici, aziende che gestiscono l'opera, "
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
        if not cerca:
            scelta, _ = chiedi_ai("Conosci bene Wikipedia in italiano. Rispondi solo con JSON valido.",
                                  f"""Argomento di un documentario: {idea}
Dammi 3 titoli ESATTI di voci esistenti di Wikipedia in italiano che contengono i fatti principali
(l'opera stessa, la tecnica costruttiva, il luogo). Formato: {{"voci":["","",""]}}""", max_token=4000)
            try:
                cerca = "|".join(estrai_json(scelta).get("voci", [])) or idea
            except SystemExit:
                cerca = idea  # piano di riserva: si cerca con l'idea stessa
            print(f"  termini scelti dal Ricercatore: {cerca}")
        termini = [t.strip() for t in cerca.split("|") if t.strip()]
        termine = termini[0]
        materiale, visti = [], set()
        for t in termini:
            for m in wikipedia(t, "it") + (wikipedia(t, "en", quante=1) if t == termini[0] else []):
                if m["url"] not in visti:
                    visti.add(m["url"])
                    materiale.append(m)
        materiale = materiale[:6]
        if not materiale:
            sys.exit(f"Nessuna pagina Wikipedia trovata per \"{termine}\": prova con --cerca e un termine piu' semplice")
        print(f"  lette {len(materiale)} pagine Wikipedia: " + ", ".join(m["titolo"] for m in materiale))
        citati = [u for m in materiale for u in m["fonti_citate_da_wikipedia"]]
        originali = fonti_originali(citati, termini)
        print(f"  {len(originali)} fonti originali lette (siti e documenti citati da Wikipedia)")
        materiale += originali
        testi = "\n\n".join(f"[FONTE {i}] {m['titolo']} - {m['url']}\n{m['testo']}" for i, m in enumerate(materiale, 1))
        richiesta += f"""

Usa SOLO i testi qui sotto. Ogni fatto deve citare il numero [FONTE n] da cui viene.
Le "Fonti originali" (enti, studiosi, documenti) valgono piu' di Wikipedia: per i numeri preferiscile e, se un numero
di Wikipedia e' confermato da una fonte originale, cita entrambe. Se non sono d'accordo, mettilo in "contraddizioni".
Nell'elenco "fonti" metti esattamente queste pagine con lo stesso numero. Se un dato non c'e' nei testi, non inventarlo:
mettilo in "da_verificare".

{testi}"""
        discussioni = reddit(termine, quanti=8, periodo="all", commenti=3)
        print(f"  {len(discussioni)} discussioni Reddit lette dall'API")
        if discussioni:
            richiesta += f"""

Discussioni Reddit sull'argomento. NON sono fonti di fatti: usale solo per capire cosa incuriosisce la gente,
quali domande fa e quali convinzioni sbagliate ha. Aggiungi al JSON il campo
"pubblico": {{"domande":[""],"convinzioni_sbagliate":[""],"curiosita":[""]}}.

{json_compatto(discussioni)}"""
        testo, _ = chiedi_ai(istruzioni, richiesta, max_token=8000)
        pagine = [{"titolo": m["titolo"], "url": m["url"]} for m in materiale]
    ricerca = estrai_json(testo)
    if FORNITORE != "anthropic" and not discussioni and os.environ.get("RICERCA_GOOGLE") == "si":
        pubblico = pubblico_da_google(idea)
        if pubblico:
            ricerca["pubblico"] = pubblico
    if FORNITORE != "anthropic":
        ricerca["discussioni_reddit"] = [{k: d[k] for k in ("titolo", "subreddit", "voti", "commenti", "url")} for d in discussioni]
        ricerca["approfondimenti_da_wikipedia"] = sorted({u for m in materiale for u in m.get("fonti_citate_da_wikipedia", [])})[:30]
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
