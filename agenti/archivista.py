"""YtB.Vid. -AI Archivista — agente Archivista.

Per ogni ripresa della regia cerca materiale libero, lo scarica e registra la licenza:
  - pixabay_video / pixabay_foto -> Pixabay (chiave PIXABAY_API_KEY nei Secrets)
  - wikimedia                    -> Wikimedia Commons (nessuna chiave)
  - grafica                      -> saltata: la disegna il Montatore

Risultato in output/<video>/archivio/:
  <ripresa>.mp4 / <ripresa>.jpg   il file scelto (video tagliati a max 12 s, 1080p, senza audio)
  materiale.json                  cosa e' stato scelto, con licenza, autore e pagina d'origine
  crediti.txt                     testo pronto da incollare nella descrizione YouTube
  provino.jpg                     tutte le scelte in un'unica immagine, per il controllo

Uso:
  python agenti/archivista.py regia/acquedotto_vergine.json
  python agenti/archivista.py regia/acquedotto_vergine.json --solo g2,a1   # solo alcune riprese
  python agenti/archivista.py regia/acquedotto_vergine.json --forza       # rifai anche quelle gia' trovate
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, os.path.dirname(__file__))
from comune import estrai_json, guarda_immagini  # noqa: E402

UA = {"User-Agent": "YtBVid-AI/1.0 (https://github.com/rroki130697-dotcom/fabbrica-video)"}
PIXABAY_VIDEO = "https://pixabay.com/api/videos/"
PIXABAY_FOTO = "https://pixabay.com/api/"
COMMONS = "https://commons.wikimedia.org/w/api.php"
# licenze utilizzabili su YouTube (con attribuzione quando richiesta)
LICENZE_OK = re.compile(r"^(public domain|pd|cc0|cc[- ]by(-sa)?( \d\.\d)?|cc[- ]by(-sa)?[- ]\d\.\d.*)", re.I)
DURATA_MAX = 12  # secondi tenuti per ogni clip


def get(url, params, tentativi=3):
    for i in range(tentativi):
        r = requests.get(url, params=params, headers=UA, timeout=25)  # una biblioteca lenta non deve bloccare tutto
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503):
            time.sleep(5 * (i + 1))
            continue
        raise RuntimeError(f"{url} -> {r.status_code}: {r.text[:200]}")
    raise RuntimeError(f"{url} non risponde")


def scarica(url, dest):
    with requests.get(url, headers=UA, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for blocco in r.iter_content(1 << 20):
                f.write(blocco)


def pulisci_html(t):
    return re.sub(r"<[^>]+>", "", t or "").strip()


# ---------- Pixabay ----------
SCARTA = ("animation", "animated", "abstract", "background", "transition", "3d", "cgi", "render", "loop",
          "motion graphic", "intro", "logo", "particles", "ai generated", "generated")
PAROLE_VUOTE = {"di", "del", "della", "dei", "e", "a", "the", "of", "in", "da", "with", "and"}


def pertinenza(testo, tag):
    """Quante parole della ricerca compaiono nei tag. Servono tutte (max 3 considerate)."""
    parole = [w.lower() for w in testo.split() if w.lower() not in PAROLE_VUOTE][:3]
    tag = (tag or "").lower()
    trovate = sum(1 for w in parole if w.rstrip("s") in tag)
    return trovate, len(parole)


def filtra(candidati, testo):
    """Tieni solo i risultati con tutte le parole chiave nei tag; prima i piu' pertinenti, poi i piu' scaricati."""
    buoni = []
    for c in candidati:
        tag = (c.get("tag") or "").lower()
        if any(w in tag for w in SCARTA):
            continue  # animazioni, sfondi astratti, 3D: non sono riprese vere
        if c["tipo"] == "video" and (c.get("durata") or 0) < 8:
            continue  # troppo corta per tagliarne 12 secondi puliti
        trovate, servono = pertinenza(testo, c.get("tag"))
        if trovate >= servono:
            buoni.append(c)
    buoni.sort(key=lambda c: (c["larghezza"] >= c["altezza"], c["punteggio"]), reverse=True)
    return buoni
def cerca_pixabay_video(chiave, testo):
    dati = get(PIXABAY_VIDEO, {"key": chiave, "q": testo, "per_page": 50, "safesearch": "true"})
    candidati = []
    for h in dati.get("hits", []):
        v = h["videos"].get("large") or {}
        if not v.get("url") or v.get("width", 0) < 1920:
            v = h["videos"].get("medium") or {}
        if not v.get("url") or v.get("width", 0) < 1280:
            continue
        candidati.append({
            "tipo": "video", "url": v["url"], "larghezza": v["width"], "altezza": v["height"],
            "durata": h.get("duration"), "autore": h.get("user"), "pagina": h.get("pageURL"),
            "licenza": "Pixabay Content License", "fonte": "Pixabay", "punteggio": h.get("downloads", 0),
            "tag": h.get("tags", ""),
            "anteprima": (h["videos"].get("small") or {}).get("thumbnail") or (h["videos"].get("tiny") or {}).get("thumbnail")
                         or (f"https://i.vimeocdn.com/video/{h['picture_id']}_640x360.jpg" if h.get("picture_id") else None),
        })
    return filtra(candidati, testo)


def cerca_pixabay_foto(chiave, testo):
    dati = get(PIXABAY_FOTO, {"key": chiave, "q": testo, "per_page": 50, "image_type": "photo",
                              "orientation": "horizontal", "safesearch": "true"})
    return filtra([{
        "tipo": "foto", "url": h["largeImageURL"], "larghezza": h.get("imageWidth"), "altezza": h.get("imageHeight"),
        "autore": h.get("user"), "pagina": h.get("pageURL"), "licenza": "Pixabay Content License",
        "fonte": "Pixabay", "punteggio": h.get("downloads", 0), "tag": h.get("tags", ""),
        "anteprima": h.get("webformatURL"),
    } for h in dati.get("hits", [])], testo)


# ---------- Wikimedia Commons ----------
def cerca_wikimedia(testo):
    dati = get(COMMONS, {
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{testo} filetype:bitmap",
        "gsrnamespace": 6, "gsrlimit": 15, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
    })
    pagine = sorted((dati.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    candidati = []
    for p in pagine:
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        licenza = pulisci_html(meta.get("LicenseShortName", {}).get("value"))
        if ii.get("mime") not in ("image/jpeg", "image/png") or not LICENZE_OK.match(licenza or ""):
            continue
        if (ii.get("width") or 0) < 800:
            continue
        candidati.append({
            "tipo": "foto", "url": ii.get("thumburl") or ii.get("url"),
            "larghezza": ii.get("width"), "altezza": ii.get("height"),
            "autore": pulisci_html(meta.get("Artist", {}).get("value")) or "Sconosciuto",
            "titolo": p.get("title", "").replace("File:", ""),
            "pagina": ii.get("descriptionurl"), "licenza": licenza, "fonte": "Wikimedia Commons",
            "anteprima": (re.sub(r"/\d+px-", "/500px-", ii.get("thumburl") or "") if "px-" in (ii.get("thumburl") or "")
                          else (ii.get("thumburl") or ii.get("url"))),
            "_testo": " ".join([p.get("title", ""), pulisci_html(meta.get("ImageDescription", {}).get("value")) or "",
                                pulisci_html(meta.get("Categories", {}).get("value")) or ""]).lower(),
        })
    return candidati


# ---------- altre biblioteche libere (nessuna chiave): piu' scelta per ogni ripresa ----------
def cerca_openverse(testo):
    """Openverse: milioni di foto con licenza libera (Flickr, musei, archivi), solo licenze che permettono l'uso commerciale."""
    dati = get("https://api.openverse.org/v1/images/", {"q": testo, "license_type": "commercial", "page_size": 20,
                                                         "aspect_ratio": "wide,square", "size": "large,medium"})
    out = []
    for h in dati.get("results", []):
        if not h.get("url") or (h.get("width") or 0) < 1000:
            continue
        lic = f"CC {h.get('license', '').upper()} {h.get('license_version') or ''}".strip().replace("CC CC0", "CC0").replace("CC PDM", "Public domain")
        out.append({"tipo": "foto", "url": h["url"], "larghezza": h.get("width"), "altezza": h.get("height"),
                    "autore": h.get("creator") or "Sconosciuto", "titolo": h.get("title") or "", "pagina": h.get("foreign_landing_url") or h["url"],
                    "licenza": lic, "fonte": f"Openverse ({h.get('source', '')})", "anteprima": h.get("thumbnail") or h["url"]})
    return out


def cerca_aic(testo):
    """Art Institute of Chicago: opere in pubblico dominio (CC0), immagini IIIF ad alta risoluzione."""
    dati = get("https://api.artic.edu/api/v1/artworks/search", {"q": testo, "limit": 15, "query[term][is_public_domain]": "true",
                                                                 "fields": "id,title,artist_title,image_id,is_public_domain"})
    iiif = (dati.get("config") or {}).get("iiif_url") or "https://www.artic.edu/iiif/2"
    return [{"tipo": "foto", "url": f"{iiif}/{h['image_id']}/full/1686,/0/default.jpg", "larghezza": None, "altezza": None,
             "autore": h.get("artist_title") or "Art Institute of Chicago", "titolo": h.get("title", ""),
             "pagina": f"https://www.artic.edu/artworks/{h['id']}", "licenza": "CC0 (Art Institute of Chicago)",
             "fonte": "Art Institute of Chicago", "anteprima": f"{iiif}/{h['image_id']}/full/400,/0/default.jpg"}
            for h in dati.get("data", []) if h.get("image_id") and h.get("is_public_domain")]


def cerca_cleveland(testo):
    """Cleveland Museum of Art: oltre 60.000 opere CC0, foto storiche comprese."""
    dati = get("https://openaccess-api.clevelandart.org/api/artworks/", {"q": testo, "cc0": 1, "has_image": 1, "limit": 15})
    out = []
    for h in dati.get("data", []):
        img = (h.get("images") or {})
        grande = (img.get("print") or img.get("web") or {}).get("url")
        if grande:
            out.append({"tipo": "foto", "url": grande, "larghezza": None, "altezza": None,
                        "autore": ", ".join(c.get("description", "") for c in h.get("creators") or [])[:80] or "Cleveland Museum of Art",
                        "titolo": h.get("title", ""), "pagina": h.get("url"), "licenza": "CC0 (Cleveland Museum of Art)",
                        "fonte": "Cleveland Museum of Art", "anteprima": (img.get("web") or {}).get("url") or grande})
    return out


def cerca_europeana(testo):
    """Europeana: archivi e musei di tutta Europa, solo materiale riutilizzabile liberamente."""
    dati = get("https://api.europeana.eu/record/v2/search.json", {"wskey": os.environ.get("EUROPEANA_API_KEY") or "api2demo", "query": testo,
                                                                   "reusability": "open", "media": "true", "qf": "TYPE:IMAGE", "rows": 15})
    out = []
    for h in dati.get("items", []):
        url = (h.get("edmIsShownBy") or [None])[0]
        lic = (h.get("rights") or [""])[0]
        if not url or not re.search(r"publicdomain|/by/|/by-sa/|zero", lic):
            continue
        out.append({"tipo": "foto", "url": url, "larghezza": None, "altezza": None, "autore": ((h.get("dcCreator") or ["Europeana"])[0])[:80],
                    "titolo": (h.get("title") or [""])[0], "pagina": h.get("guid") or url, "licenza": lic, "fonte": f"Europeana ({(h.get('dataProvider') or [''])[0]})",
                    "anteprima": (h.get("edmPreview") or [url])[0]})
    return out


def cerca_wellcome(testo):
    """Wellcome Collection: immagini storiche di scienza, medicina, mappe e societa' (pubblico dominio / CC BY)."""
    dati = get("https://api.wellcomecollection.org/catalogue/v2/images", {"query": testo, "pageSize": 15, "locations.license": "pdm,cc-0,cc-by"})
    out = []
    for h in dati.get("results", []):
        loc = (h.get("locations") or [{}])[0]
        info = loc.get("url", "")
        if not info.endswith("info.json"):
            continue
        radice = info[:-len("/info.json")]
        lic = (loc.get("license") or {}).get("label", "")
        out.append({"tipo": "foto", "url": radice + "/full/1600,/0/default.jpg", "larghezza": None, "altezza": None,
                    "autore": "Wellcome Collection", "titolo": (h.get("source") or {}).get("title", ""),
                    "pagina": f"https://wellcomecollection.org/works/{(h.get('source') or {}).get('id', '')}", "licenza": lic,
                    "fonte": "Wellcome Collection", "anteprima": radice + "/full/400,/0/default.jpg"})
    return out


def cerca_pexels(testo):
    """Pexels (foto e video stock gratuiti): usato solo se nei Secrets c'e' PEXELS_API_KEY."""
    k = os.environ.get("PEXELS_API_KEY")
    if not k:
        return []
    r = requests.get("https://api.pexels.com/v1/search", params={"query": testo, "per_page": 15, "orientation": "landscape"},
                     headers={**UA, "Authorization": k}, timeout=60)
    r.raise_for_status()
    return [{"tipo": "foto", "url": h["src"]["large2x"], "larghezza": h.get("width"), "altezza": h.get("height"),
             "autore": h.get("photographer") or "Pexels", "titolo": h.get("alt") or "", "pagina": h["url"],
             "licenza": "Pexels License", "fonte": "Pexels", "anteprima": h["src"]["medium"]} for h in r.json().get("photos", [])]


def cerca_loc(testo):
    """Library of Congress: foto storiche, mappe e stampe senza restrizioni note."""
    dati = get("https://www.loc.gov/photos/", {"q": testo, "fo": "json", "c": 15})
    out = []
    for h in dati.get("results", []):
        imgs = [u for u in h.get("image_url", []) if u.split("#")[0].endswith((".jpg", ".jpeg"))]
        formati = " ".join(h.get("original_format") or []).lower()
        if not imgs or h.get("access_restricted") or not re.search(r"photo|print|map|drawing|negative", formati):
            continue  # niente pagine di libri o manoscritti
        diritti = " ".join(h.get("rights") or []) if isinstance(h.get("rights"), list) else str(h.get("rights") or "")
        if diritti and "no known restrictions" not in diritti.lower() and "public domain" not in diritti.lower():
            continue
        grande = imgs[-1].split("#")[0]
        out.append({"tipo": "foto", "url": grande, "larghezza": None, "altezza": None, "autore": "Library of Congress",
                    "titolo": h.get("title", ""), "pagina": h.get("url") or h.get("id"), "licenza": "Library of Congress - no known restrictions",
                    "fonte": "Library of Congress", "anteprima": imgs[0].split("#")[0]})
    return out


def cerca_nasa(testo):
    dati = get("https://images-api.nasa.gov/search", {"q": testo, "media_type": "image"})
    out = []
    for it in (dati.get("collection") or {}).get("items", [])[:12]:
        d = (it.get("data") or [{}])[0]
        nid = d.get("nasa_id")
        if not nid:
            continue
        out.append({"tipo": "foto", "url": f"https://images-assets.nasa.gov/image/{nid}/{nid}~large.jpg", "larghezza": None, "altezza": None,
                    "autore": d.get("photographer") or d.get("center") or "NASA", "titolo": d.get("title", ""),
                    "pagina": f"https://images.nasa.gov/details/{nid}", "licenza": "NASA (pubblico dominio)", "fonte": "NASA",
                    "anteprima": (it.get("links") or [{}])[0].get("href")})
    return out


GUASTE = {}  # biblioteca -> errori di fila in questo lavoro


def cerca_ovunque(chiave, testo, gia_usate):
    """Cerca la stessa cosa in tutte le biblioteche libere e mescola i risultati: poi gli occhi scelgono la migliore."""
    fonti = [("Wikimedia", lambda: cerca("wikimedia", chiave, testo, gia_usate)),
             ("Openverse", lambda: cerca_openverse(testo)),
             ("Pixabay foto", lambda: cerca_pixabay_foto(chiave, testo) if chiave else []),
             ("Pixabay video", lambda: cerca_pixabay_video(chiave, testo) if chiave else []),
             ("Pexels", lambda: cerca_pexels(testo)),
             ("Library of Congress", lambda: cerca_loc(testo)),
             ("Europeana", lambda: cerca_europeana(testo)),
             ("Art Institute of Chicago", lambda: cerca_aic(testo)),
             ("Cleveland Museum", lambda: cerca_cleveland(testo)),
             ("Wellcome Collection", lambda: cerca_wellcome(testo)),
             ("NASA", lambda: cerca_nasa(testo) if re.search(r"spazi|space|luna|moon|mars|marte|nasa|apollo|razzo|rocket|satellit|terra vista|earth from", testo, re.I) else [])]
    gruppi = []
    for nome, funzione in fonti:
        if GUASTE.get(nome, 0) >= 3:
            continue  # biblioteca fuori servizio oggi: non si perde altro tempo
        try:
            trovati = [c for c in funzione() if c.get("pagina") not in gia_usate and c.get("url") not in gia_usate]
            GUASTE[nome] = 0
        except Exception as e:
            print(f"    {nome}: errore ({str(e)[:60]})")
            trovati = []
            GUASTE[nome] = GUASTE.get(nome, 0) + 1
            if GUASTE[nome] == 3:
                print(f"    {nome}: 3 errori di fila, la salto per il resto del lavoro")
        for c in trovati:
            c.pop("_testo", None)
        if trovati:
            gruppi.append(trovati)
        print(f"    {nome}: {len(trovati)}")
    random.shuffle(gruppi)  # ogni ripresa parte da una biblioteca diversa: piu' varieta'
    misti = []
    for k in range(3):
        misti += [g[k] for g in gruppi if k < len(g)]  # i primi 3 di ogni biblioteca, alternati
    return misti


def varianti(testo):
    """La frase intera, poi via via piu' corta (minimo 2 parole): Wikimedia trova poco con frasi lunghe."""
    vuote = {"di", "del", "della", "dei", "e", "a", "the", "of", "in", "via", "da"}
    parole = testo.split()
    risultato = []
    for n in range(len(parole), 1, -1):
        pezzo = parole[:n]
        if pezzo[-1].lower() in vuote or sum(w.lower() not in vuote for w in pezzo) < 2:
            continue
        risultato.append(" ".join(pezzo))
    return risultato or [testo]


GENERICHE = {"santa", "santo", "san", "maria", "chiesa", "church", "basilica", "historic", "historical", "storico",
             "storica", "antico", "antica", "old", "view", "veduta", "map", "mappa", "dome", "cupola", "photo", "foto",
             "painting", "dipinto", "engraving", "incisione", "city", "città", "italy", "italia", "della", "delle", "degli",
             "the", "and", "with", "from"}


def distintive(testo):
    """Le parole che identificano davvero il soggetto (nomi propri, luoghi): almeno una deve comparire nel file."""
    return [w for w in re.findall(r"\w+", testo.lower()) if len(w) > 3 and w not in GENERICHE]


def cerca(fonte, chiave, testo, gia_usate):
    for q in (varianti(testo) if fonte == "wikimedia" else [testo]):
        if fonte == "pixabay_video":
            candidati = cerca_pixabay_video(chiave, q)
        elif fonte == "pixabay_foto":
            candidati = cerca_pixabay_foto(chiave, q)
        else:
            candidati = cerca_wikimedia(q)
        candidati = [c for c in candidati if c["pagina"] not in gia_usate]
        if fonte == "wikimedia":
            chiavi = distintive(testo)
            # la ricerca accorciata non deve portare a un soggetto diverso (es. un'altra chiesa "Santa Maria")
            candidati = [c for c in candidati if not chiavi or any(k in c["_testo"] for k in chiavi)]
        for c in candidati:
            c.pop("_testo", None)
        if candidati:
            if q != testo:
                print(f"  trovato con la ricerca piu' corta: \"{q}\"")
            return candidati
        time.sleep(0.5)
    return []


# ---------- ricostruzioni generate (Gemini, piano a pagamento) ----------
MODELLI_IMMAGINI = [m.strip() for m in os.environ.get("MODELLI_IMMAGINI", "").split(",") if m.strip()]
STILE_RICOSTRUZIONE = (" Cinematic documentary still, photorealistic, historically accurate, natural light, "
                       "shallow depth of field, 16:9 widescreen, no text, no watermark, no modern objects.")


def genera_ricostruzione(prompt, dest):
    """Immagine generata per le scene storiche senza foto. Se il modello non e' disponibile ritorna False."""
    import base64
    chiave = os.environ.get("GEMINI_API_KEY")
    if not chiave or not MODELLI_IMMAGINI:
        return False, "generazione immagini non attiva (serve la fatturazione su Gemini)"
    ultimo = ""
    for modello in MODELLI_IMMAGINI:
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{modello}:generateContent",
                          params={"key": chiave}, timeout=180, json={
                              "contents": [{"parts": [{"text": prompt + STILE_RICOSTRUZIONE}]}],
                              "generationConfig": {"responseModalities": ["IMAGE"],
                                                   "imageConfig": {"aspectRatio": "16:9", "imageSize": "2K"}}})
        if r.status_code == 200:
            for parte in ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts", []):
                dati = (parte.get("inlineData") or parte.get("inline_data") or {}).get("data")
                if dati:
                    grezzo = dest.with_suffix(".raw")
                    grezzo.write_bytes(base64.b64decode(dati))
                    prepara_foto(grezzo, dest)
                    grezzo.unlink()
                    return True, modello
            ultimo = f"{modello}: risposta senza immagine"
        else:
            ultimo = f"{modello} HTTP {r.status_code}: {r.text[:150]}"
    return False, ultimo


# ---------- gli occhi del regista ----------
OCCHI = """Sei il direttore della fotografia di un documentario YouTube di altissimo livello.
Per una ripresa ti mostro alcune immagini candidate (per i video, un fotogramma). Scegli quella che mostra
ESATTAMENTE il soggetto richiesto ed e' bella da vedere a tutto schermo.
Scarta senza pieta': soggetto diverso o generico, luogo sbagliato, oggetti moderni in una scena storica,
scritte o loghi o filigrane sopra, aspetto finto/3D/AI, immagini sfocate, verticali, rovinate o banali.
Rispondi solo con JSON valido."""


RISERVA = [(0, None, "")]  # la candidata migliore vista finora, anche sotto il 6


def scegli_con_gli_occhi(r, candidati, contesto):
    """Gemini guarda fino a 6 candidati e sceglie il migliore; None se nessuno e' all'altezza."""
    validi, immagini = [], []
    for c in candidati[:12]:
        if not c.get("anteprima"):
            continue
        try:
            img = requests.get(c["anteprima"], headers=UA, timeout=30)
            if img.status_code == 200 and len(img.content) > 2000:
                validi.append(c)
                immagini.append(img.content)
        except requests.RequestException:
            continue
        if len(validi) == 8:
            break
    if not validi:
        return candidati[0] if candidati else None, "nessuna anteprima: scelta per parole chiave"
    richiesta = f"""Ripresa: {r.get('descrizione')}
Cosa dice la voce in quel momento: "{contesto}"
Ricerca usata: "{r.get('cerca')}"
Dai un voto 0-10 a ogni immagine (pertinenza + bellezza). Formato:
{{"voti":[{{"immagine":1,"voto":0,"motivo":"breve"}}],"migliore":1}}
Se nessuna merita almeno 6, metti "migliore": 0."""
    try:
        esito = estrai_json(guarda_immagini(OCCHI, richiesta, immagini))
    except (Exception, SystemExit) as e:
        return validi[0], f"occhi non disponibili ({e}): scelta per parole chiave"
    n = int(esito.get("migliore") or 0)
    voti = {int(v.get("immagine", 0)): v for v in esito.get("voti", [])}
    migliori = sorted(((v.get("voto") or 0, k) for k, v in voti.items() if 1 <= k <= len(validi)), reverse=True)
    if migliori and migliori[0][0] > RISERVA[0][0]:
        RISERVA[0] = (migliori[0][0], validi[migliori[0][1] - 1], voti[migliori[0][1]].get("motivo", ""))
    if n < 1 or n > len(validi) or voti.get(n, {}).get("voto", 10) < 6:
        motivi = "; ".join(f"{k}:{v.get('voto')} {v.get('motivo', '')}" for k, v in sorted(voti.items()))[:300]
        return None, f"scartate tutte ({motivi})"
    return validi[n - 1], f"voto {voti.get(n, {}).get('voto')}: {voti.get(n, {}).get('motivo', '')}"


# ---------- preparazione file ----------
def prepara_video(sorgente, dest):
    """Max DURATA_MAX secondi dal centro della clip, 1080p, senza audio."""
    durata = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(sorgente)],
        capture_output=True, text=True, check=True).stdout.strip() or 0)
    inizio = max(0.0, (durata - DURATA_MAX) / 2)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", f"{inizio:.2f}", "-i", str(sorgente), "-t", str(DURATA_MAX),
        "-an", "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", str(dest),
    ], check=True)


def prepara_foto(sorgente, dest):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(sorgente),
                    "-vf", "scale='min(2400,iw)':-2", "-q:v", "3", str(dest)], check=True)


def provino(materiale, cartella):
    """Un'immagine con tutte le scelte, 4 per riga, con l'id della ripresa."""
    miniature = []
    for m in materiale:
        if not m.get("file"):
            continue
        f = cartella / m["file"]
        mini = cartella / f"_mini_{m['id']}.jpg"
        ingresso = ["-ss", "2", "-i", str(f)] if f.suffix == ".mp4" else ["-i", str(f)]
        testo = f"{m['id']}  {m['fonte']}".replace(":", " ")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ingresso, "-frames:v", "1", "-vf",
                        "scale=480:270:force_original_aspect_ratio=increase,crop=480:270,"
                        f"drawbox=y=230:w=480:h=40:color=black@0.7:t=fill,"
                        f"drawtext=text='{testo}':x=10:y=240:fontsize=20:fontcolor=white", str(mini)], check=True)
        miniature.append(mini)
    if not miniature:
        return
    per_riga = 4
    while len(miniature) % per_riga:
        vuota = cartella / f"_mini_vuota_{len(miniature)}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=480x270",
                        "-frames:v", "1", str(vuota)], check=True)
        miniature.append(vuota)
    righe = len(miniature) // per_riga
    ingressi = sum([["-i", str(m)] for m in miniature], [])
    layout = "|".join(f"{(i % per_riga) * 480}_{(i // per_riga) * 270}" for i in range(len(miniature)))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ingressi, "-filter_complex",
                    f"xstack=inputs={len(miniature)}:layout={layout}", "-q:v", "3",
                    str(cartella / "provino.jpg")], check=True)
    for m in miniature:
        m.unlink()
    print(f"Provino: {righe} righe")


def crediti(materiale):
    righe = ["Immagini e filmati:"]
    for m in materiale:
        if not m.get("file"):
            continue
        if m["fonte"] == "Ricostruzione generata":
            continue
        if m["fonte"] == "Wikimedia Commons":
            righe.append(f"- {m.get('titolo', '')} - {m['autore']}, {m['licenza']}, via Wikimedia Commons: {m['pagina']}")
        elif m["fonte"] == "Pixabay":
            righe.append(f"- {m['autore']} su Pixabay: {m['pagina']}")
        else:
            # Pexels, Openverse, Europeana, musei, Library of Congress, NASA...: fonte e licenza vere
            # (prima tutto finiva come "su Pixabay", crediti sbagliati nella descrizione YouTube)
            autore = str(m.get("autore") or "").strip()
            if not autore or autore.startswith("http"):
                autore = "Autore sconosciuto"
            titolo = str(m.get("titolo") or "").strip()
            fonte = m["fonte"]
            lic = str(m.get("licenza") or "").strip()
            pezzi = [x for x in (titolo, autore if autore != fonte else "", lic) if x]
            righe.append(f"- {' - '.join(pezzi) + ', ' if pezzi else ''}via {fonte}: {m['pagina']}")
    return "\n".join(righe) + "\n"


def usate_in_altri_video(video):
    """Foto e video gia' usati negli altri video del canale: non li riprendiamo (niente contenuti ripetitivi)."""
    usate = set()
    for f in Path("output").glob("*/archivio/materiale.json"):
        if f.parent.parent.name == video:
            continue
        try:
            for m in json.loads(f.read_text()):
                if m.get("file"):
                    usate |= {m.get("pagina"), m.get("url")}
        except Exception:
            pass
    usate.discard(None)
    return usate


USATE_ALTROVE = set()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("file_regia")
    p.add_argument("--solo", help="solo queste riprese, separate da virgola")
    p.add_argument("--forza", action="store_true")
    a = p.parse_args()

    regia = json.loads(Path(a.file_regia).read_text(encoding="utf-8"))
    cartella = Path("output") / regia["video"] / "archivio"
    cartella.mkdir(parents=True, exist_ok=True)
    indice_path = cartella / "materiale.json"
    precedente = {m["id"]: m for m in json.loads(indice_path.read_text())} if indice_path.exists() else {}
    solo = {x.strip() for x in (a.solo or "").split(",") if x.strip()}
    chiave = os.environ.get("PIXABAY_API_KEY")
    USATE_ALTROVE.update(usate_in_altri_video(regia["video"]))
    print(f"Escludo {len(USATE_ALTROVE)} foto/video gia' usati negli altri video del canale")

    materiale, mancanti = [], []
    for scena in regia["scene"]:
        for r in scena["riprese"]:
            base = {"id": r["id"], "scena": scena["id"], "descrizione": r["descrizione"], "fonte_richiesta": r["fonte"]}
            if r["fonte"] == "grafica":
                materiale.append({**base, "fonte": "grafica"})
                continue
            vecchio = precedente.get(r["id"])
            if solo and r["id"] not in solo:
                materiale.append(vecchio or {**base, "fonte": "non cercata"})
                continue
            if vecchio and vecchio.get("file") and (cartella / vecchio["file"]).exists() and not a.forza:
                materiale.append(vecchio)
                continue
            if r["fonte"] == "ricostruzione":
                dest = cartella / f"{r['id']}.jpg"
                print(f"- {r['id']} (ricostruzione): {r.get('prompt', '')[:90]}")
                ok, info = genera_ricostruzione(r.get("prompt", ""), dest)
                print(f"  {'generata con ' + info if ok else info}")
                if ok:
                    materiale.append({**base, "fonte": "Ricostruzione generata", "tipo": "foto", "file": dest.name,
                                      "autore": "YtB.Vid. -AI", "licenza": "generata con AI", "pagina": None})
                else:
                    mancanti.append(r["id"])
                    materiale.append({**base, "fonte": "da trovare", "prompt": r.get("prompt")})
                continue
            print(f"- {r['id']} ({r['fonte']}): cerco \"{r['cerca']}\"")
            if r["fonte"].startswith("pixabay") and not chiave:
                sys.exit("Manca PIXABAY_API_KEY nei Secrets")
            # niente doppioni: escludi cio' che e' gia' usato in altre riprese di questo video
            gia_usate = {m.get("pagina") for m in materiale if m.get("file")} | USATE_ALTROVE
            gia_usate |= {m.get("pagina") for k, m in precedente.items() if k != r["id"] and m.get("file")}
            scelto, candidati = None, []
            ricerche = [(r["fonte"], r["cerca"])] + [(alt.get("fonte", r["fonte"]), alt.get("cerca"))
                                                     for alt in r.get("alternative", []) if alt.get("cerca")]
            ovunque = (r.get("motion") or {}).get("tipo") == "foto"  # stile tavolo: servono foto, da qualsiasi biblioteca libera
            RISERVA[0] = (0, None, "")
            luogo = (regia.get("luogo") or {}).get("nome")
            if ovunque and luogo:
                ricerche = ricerche[:3] + [(r["fonte"], f"{luogo} {r['cerca'].split()[0]}")]  # ultima prova: ricerca piu' semplice
            for fonte, q in ricerche[:4]:
                try:
                    candidati = cerca_ovunque(chiave, q, gia_usate) if ovunque else cerca(fonte, chiave, q, gia_usate)
                except Exception as e:
                    print(f"  errore nella ricerca \"{q}\": {e}")
                    candidati = []
                if not candidati:
                    print(f"  \"{q}\": niente")
                    continue
                scelto, giudizio = scegli_con_gli_occhi(r, candidati, r.get("da_frase", ""))
                print(f"  \"{q}\": {giudizio}")
                if scelto:
                    break
                time.sleep(2)
            if not scelto and RISERVA[0][0] >= 4:
                scelto = RISERVA[0][1]
                print(f"  nessuna da 6: tengo la migliore vista (voto {RISERVA[0][0]}: {RISERVA[0][2]})")
            if not scelto:
                print("  niente all'altezza: la ripresa diventa una ricostruzione o una grafica")
                mancanti.append(r["id"])
                materiale.append({**base, "fonte": "da trovare"})
                continue
            grezzo = cartella / f"_grezzo_{r['id']}"
            dest = cartella / (f"{r['id']}.mp4" if scelto["tipo"] == "video" else f"{r['id']}.jpg")
            try:
                scarica(scelto["url"], grezzo)
                (prepara_video if scelto["tipo"] == "video" else prepara_foto)(grezzo, dest)
            except Exception as e:
                print(f"  errore nel download: {e}")
                mancanti.append(r["id"])
                materiale.append({**base, "fonte": "da trovare"})
                continue
            finally:
                grezzo.unlink(missing_ok=True)
            alternative = [{k: c.get(k) for k in ("pagina", "autore", "licenza")} for c in candidati[1:4]]
            materiale.append({**base, **{k: v for k, v in scelto.items() if k not in ("punteggio", "tag", "anteprima")},
                              "file": dest.name, "alternative": alternative})
            print(f"  scelto: {scelto['pagina']} ({scelto['licenza']})")
            time.sleep(1)  # gentile con le API

    indice_path.write_text(json.dumps(materiale, ensure_ascii=False, indent=1), encoding="utf-8")
    (cartella / "crediti.txt").write_text(crediti(materiale), encoding="utf-8")
    provino(materiale, cartella)
    trovate = sum(1 for m in materiale if m.get("file"))
    grafiche = sum(1 for m in materiale if m.get("fonte") == "grafica")
    print(f"Fatto: {trovate} file trovati, {grafiche} grafiche per il Montatore, {len(mancanti)} da trovare")
    if mancanti:
        print("Da trovare a mano o con un'altra ricerca: " + ", ".join(mancanti))


if __name__ == "__main__":
    main()
