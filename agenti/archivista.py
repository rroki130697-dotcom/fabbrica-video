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
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

UA = {"User-Agent": "YtBVid-AI/1.0 (https://github.com/rroki130697-dotcom/fabbrica-video)"}
PIXABAY_VIDEO = "https://pixabay.com/api/videos/"
PIXABAY_FOTO = "https://pixabay.com/api/"
COMMONS = "https://commons.wikimedia.org/w/api.php"
# licenze utilizzabili su YouTube (con attribuzione quando richiesta)
LICENZE_OK = re.compile(r"^(public domain|pd|cc0|cc[- ]by(-sa)?( \d\.\d)?|cc[- ]by(-sa)?[- ]\d\.\d.*)", re.I)
DURATA_MAX = 12  # secondi tenuti per ogni clip


def get(url, params, tentativi=3):
    for i in range(tentativi):
        r = requests.get(url, params=params, headers=UA, timeout=60)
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
        })
    return filtra(candidati, testo)


def cerca_pixabay_foto(chiave, testo):
    dati = get(PIXABAY_FOTO, {"key": chiave, "q": testo, "per_page": 50, "image_type": "photo",
                              "orientation": "horizontal", "safesearch": "true"})
    return filtra([{
        "tipo": "foto", "url": h["largeImageURL"], "larghezza": h.get("imageWidth"), "altezza": h.get("imageHeight"),
        "autore": h.get("user"), "pagina": h.get("pageURL"), "licenza": "Pixabay Content License",
        "fonte": "Pixabay", "punteggio": h.get("downloads", 0), "tag": h.get("tags", ""),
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
            "_testo": " ".join([p.get("title", ""), pulisci_html(meta.get("ImageDescription", {}).get("value")) or "",
                                pulisci_html(meta.get("Categories", {}).get("value")) or ""]).lower(),
        })
    return candidati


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
        if m["fonte"] == "Wikimedia Commons":
            righe.append(f"- {m.get('titolo', '')} - {m['autore']}, {m['licenza']}, via Wikimedia Commons: {m['pagina']}")
        else:
            righe.append(f"- {m['autore']} su Pixabay: {m['pagina']}")
    return "\n".join(righe) + "\n"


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
            print(f"- {r['id']} ({r['fonte']}): cerco \"{r['cerca']}\"")
            if r["fonte"].startswith("pixabay") and not chiave:
                sys.exit("Manca PIXABAY_API_KEY nei Secrets")
            # niente doppioni: escludi cio' che e' gia' usato in altre riprese di questo video
            gia_usate = {m.get("pagina") for m in materiale if m.get("file")}
            gia_usate |= {m.get("pagina") for k, m in precedente.items() if k != r["id"] and m.get("file")}
            try:
                candidati = cerca(r["fonte"], chiave, r["cerca"], gia_usate)
            except Exception as e:
                print(f"  errore nella ricerca: {e}")
                candidati = []
            if not candidati:
                print("  niente di utilizzabile trovato")
                mancanti.append(r["id"])
                materiale.append({**base, "fonte": "da trovare"})
                continue
            scelto = candidati[0]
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
            materiale.append({**base, **{k: v for k, v in scelto.items() if k not in ("punteggio", "tag")},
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
