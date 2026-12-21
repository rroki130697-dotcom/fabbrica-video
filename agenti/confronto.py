#!/usr/bin/env python3
"""YtB.Vid. -AI - Shorts a confronto.

Crea da zero uno Short verticale nel formato "sfida" che funziona sui canali virali:
gancio a domanda, le regole della sfida, ogni sfidante con la sua scheda numeri e pro/contro
(il favorito che delude per primo, il vincitore per ultimo), il verdetto onesto e una domanda per i commenti.

Ogni numero detto o scritto deve stare nelle fonti (Wikipedia): quelli che non ci sono vengono tolti.

  python agenti/confronto.py --tema "Venezia contro Amsterdam: chi ha costruito meglio sull'acqua?"
  python agenti/confronto.py --tema "..." --sfidanti "Venezia|Amsterdam|San Pietroburgo"
"""
import annota  # noqa: F401  (motivo degli stop visibile nell'app)
import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from comune import chiedi_ai, estrai_json, scrivi_json
from ricercatore import wikipedia
from archivista import UA, cerca_wikimedia, scegli_con_gli_occhi
from voce import GEMINI_VOCE, durata_mp3, gemini_tts, parole_da_caratteri, salva_mp3, tempi_ascoltati, tempi_stimati
from montatore import durata, effetto, ff
from shorts import controlla_audio, controlla_video, copertina, sottotitoli_ass

W, H, FPS = 1080, 1920, 30
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
CARD = (60, 430, 1020, 1200)                    # riquadro dell'immagine
GIALLO, ARANCIO, CIANO = (255, 200, 40), (255, 160, 60), (90, 200, 255)
VERDE, ROSSO, BIANCO, GRIGIO = (70, 215, 140), (255, 95, 110), (245, 247, 252), (150, 160, 185)
COLORI_SFIDANTI = [(90, 200, 255), (180, 125, 255), (255, 150, 90), (90, 220, 160)]
VIETATE = ("maledizion", "maledett", "shock", "scioccant", "non crederai", "pazzesc", "incredibil", "segreto che nessuno")

ISTRUZIONI = """Sei l'autore di Shorts "a confronto" per YtB.Vid. -AI, canale italiano di documentari brevi
(storia, ingegneria, luoghi, opere umane). Scrivi in italiano, frasi corte, ritmo veloce, tono da narratore sicuro.
Il formato e' una SFIDA tra 3 o 4 sfidanti, costruito per trattenere fino alla fine:
1. GANCIO (max 2 frasi): una domanda diretta che crea curiosita' sul vincitore.
2. SFIDA: le regole del confronto, con 3 criteri concreti e misurabili.
3. SFIDANTI in quest'ordine: per primo il favorito che delude (o il piu' famoso), poi gli outsider, per ULTIMO il vincitore.
   Per ognuno: 2-4 frasi con numeri precisi, 3 numeri per la scheda, 1-2 punti a favore e 1 contro.
4. VERDETTO onesto: chi vince e perche', ammettendo anche un suo limite.
5. DOMANDA finale per i commenti, semplice ("Tu dove vivresti?").
REGOLE FERREE:
- Usa SOLO fatti e numeri presenti nelle FONTI fornite. Nessun numero inventato o arrotondato in modo diverso.
- Scrivi i numeri in cifre come nelle fonti, senza spazi (es. 1275, 1100, 118).
- I 3 numeri della scheda di ogni sfidante devono riguardare i criteri della sfida (non abitanti o meteo se non c'entrano),
  e devono essere confrontabili tra sfidanti (stessa etichetta quando possibile).
- Titolo onesto e chiaro con i nomi degli sfidanti: niente parole come maledizione, shock, incredibile, segreto.
- Nessun contenuto ingannevole: e' un confronto divulgativo, non una classifica ufficiale.
Rispondi solo con JSON valido."""

FORMATO = """{
 "titolo": "max 70 caratteri, con i nomi degli sfidanti",
 "descrizione": "2-3 frasi + invito a commentare",
 "hashtag": ["#shorts", "...max 5"],
 "testo_copertina": "max 4 parole",
 "gancio": {"voce": "...", "scritta": "max 4 parole, la domanda", "sotto": "max 6 parole"},
 "sfida": {"voce": "...", "scritta": "La sfida", "domanda": "max 8 parole", "criteri": ["max 3 parole", "...", "..."]},
 "sfidanti": [{"nome": "...", "wiki": "titolo esatto della pagina Wikipedia usata",
               "cerca_immagine": "2-4 parole in inglese per Wikimedia Commons",
               "voce": "...", "numeri": [{"etichetta": "max 2 parole", "valore": "numero con unita' breve"}],
               "pro": ["max 4 parole"], "contro": ["max 4 parole"]}],
 "verdetto": {"vincitore": "nome identico a uno degli sfidanti", "voce": "...", "punti": ["max 5 parole", "max 5 parole"]},
 "domanda": {"voce": "...", "scritta": "max 6 parole"}
}"""


def chiedi_json(istruzioni, richiesta, max_token, tentativi=3):
    """Chiede all'AI una risposta JSON; se arriva rotta riprova (succede con le risposte lunghe)."""
    for k in range(tentativi):
        testo, _ = chiedi_ai(istruzioni, richiesta, max_token=max_token)
        try:
            return estrai_json(testo)
        except SystemExit as e:
            print(f"  risposta JSON non valida (tentativo {k + 1}): {str(e)[:80]}")
    sys.exit("ERRORE: l'AI ha risposto 3 volte con JSON non valido: riprova piu' tardi")


def slug(t):
    return re.sub(r"[^a-z0-9]+", "_", t.lower())[:50].strip("_")


def cifre(t):
    """Le sequenze di cifre di un testo, senza separatori delle migliaia (1.275 -> 1275)."""
    return {re.sub(r"[.\s'’]", "", x) for x in re.findall(r"\d[\d.\s'’]*\d|\d", t or "")}


# ---------- 1) sfidanti e fonti ----------
def scegli_sfidanti(tema):
    return chiedi_json("Scegli gli sfidanti per uno Short a confronto. Rispondi solo con JSON valido.",
                       f"Tema: {tema}\nScegli 3 o 4 sfidanti confrontabili, con pagina su Wikipedia in italiano.\n"
                       '{"sfidanti":[{"nome":"...","wiki":"titolo esatto pagina it.wikipedia"}]}', 800)["sfidanti"][:4]


def raccogli_fonti(sfidanti):
    fonti = []
    for s in sfidanti:
        pagine = wikipedia(s.get("wiki") or s["nome"], "it", quante=1, caratteri=7000) or wikipedia(s["nome"], "it", quante=1, caratteri=7000)
        if not pagine:
            print(f"  ! nessuna pagina Wikipedia per {s['nome']}")
            continue
        p = pagine[0]
        fonti.append({"nome": s["nome"], "titolo": p["titolo"], "url": p["url"], "testo": p["testo"]})
        print(f"  fonte: {p['titolo']}")
    if len(fonti) < 3:
        sys.exit("ERRORE: servono almeno 3 sfidanti con una fonte su Wikipedia")
    return fonti


# ---------- 2) copione con controllo dei numeri ----------
def numeri_non_trovati(c, fonti):
    per_nome = {f["nome"].lower(): cifre(f["testo"]) for f in fonti}
    tutte = set().union(*per_nome.values())
    problemi = []
    for s in c.get("sfidanti", []):
        sue = per_nome.get(s["nome"].lower(), tutte)
        for n in cifre(s.get("voce")) - sue - tutte:
            problemi.append(f"{s['nome']}: il numero {n} detto nella voce non e' nelle fonti")
    for parte in ("gancio", "sfida", "verdetto", "domanda"):
        for n in cifre(c.get(parte, {}).get("voce")) - tutte:
            problemi.append(f"{parte}: il numero {n} non e' nelle fonti")
    return problemi


def pulisci_schede(c, fonti):
    """Toglie dalle schede i numeri che non stanno nelle fonti."""
    per_nome = {f["nome"].lower(): cifre(f["testo"]) for f in fonti}
    tutte = set().union(*per_nome.values())
    for s in c["sfidanti"]:
        sue = per_nome.get(s["nome"].lower(), tutte)
        buoni = []
        for n in s.get("numeri", []):
            cf = cifre(n.get("valore"))
            if cf and cf <= (sue | tutte):
                buoni.append(n)
            else:
                print(f"  scheda {s['nome']}: tolto '{n.get('etichetta')}: {n.get('valore')}' (non nelle fonti)")
        s["numeri"] = buoni[:3]


def scrivi_copione(tema, fonti, parole):
    blocchi = "\n\n".join(f"### FONTE per {f['nome']} - {f['titolo']} ({f['url']})\n{f['testo']}" for f in fonti)
    richiesta = (f"TEMA: {tema}\nSFIDANTI: {', '.join(f['nome'] for f in fonti)}\n"
                 f"Lunghezza totale della voce: circa {parole} parole (tutte le parti insieme).\n\nFORMATO:\n{FORMATO}\n\nFONTI:\n{blocchi}")
    nota = ""
    for tentativo in range(3):
        c = chiedi_json(ISTRUZIONI, richiesta + nota, 6000)
        problemi = numeri_non_trovati(c, fonti)
        n_parole = sum(len(x.get("voce", "").split()) for x in [c.get("gancio", {}), c.get("sfida", {}), *c.get("sfidanti", []), c.get("verdetto", {}), c.get("domanda", {})])
        if n_parole < parole * 0.75:
            problemi.append(f"la voce ha solo {n_parole} parole: ne servono circa {parole} (allunga le parti degli sfidanti con fatti dalle fonti)")
        titolo = c.get("titolo", "").lower()
        problemi += [f"titolo con parola acchiappaclic '{v}'" for v in VIETATE if v in titolo]
        if not problemi:
            return c
        print("  da correggere: " + "; ".join(problemi))
        nota = "\n\nCORREGGI QUESTI ERRORI della versione precedente (usa solo numeri presenti nelle fonti):\n- " + "\n- ".join(problemi)
    sys.exit("ERRORE: il copione contiene ancora numeri non presenti nelle fonti: " + "; ".join(problemi)[:600])


# ---------- 3) immagini (Wikimedia, scelte guardandole) ----------
def scarica_immagine(cand, dest):
    """Prova la versione grande, poi 1280 px, poi l'originale; dice cosa e' andato storto."""
    url = cand.get("url") or ""
    prove = [url, re.sub(r"/\d+px-", "/1280px-", url), re.sub(r"/thumb(/.+)/[^/]+$", r"\1", url)]
    for u in dict.fromkeys(x for x in prove if x):
        for tentativo in range(3):
            try:
                r = requests.get(u, headers=UA, timeout=60)
            except requests.RequestException as e:
                print(f"    download fallito ({e.__class__.__name__}) {u[:90]}")
                break
            if r.status_code == 429:
                time.sleep(5 * (tentativo + 1))
                continue
            if r.status_code == 200 and len(r.content) > 20000:
                dest.write_bytes(r.content)
                try:
                    Image.open(dest).convert("RGB").save(dest, quality=92)
                    return True
                except Exception:
                    print(f"    file non leggibile {u[:90]}")
            else:
                print(f"    HTTP {r.status_code} {u[:90]}")
            break
    return False


def nome_inglese(titolo_it):
    """Il titolo inglese della pagina Wikipedia: su Wikimedia Commons le foto sono descritte in inglese."""
    try:
        d = requests.get("https://it.wikipedia.org/w/api.php", params={"action": "query", "titles": titolo_it, "prop": "langlinks",
                         "lllang": "en", "redirects": 1, "format": "json"}, headers=UA, timeout=30).json()
        pg = next(iter(d["query"]["pages"].values()))
        return (pg.get("langlinks") or [{}])[0].get("*") or titolo_it
    except Exception:
        return titolo_it


def immagini(c, cartella):
    for k, s in enumerate(c["sfidanti"]):
        dest = cartella / f"sfidante_{k + 1}.jpg"
        candidati, visti = [], set()
        inglese = nome_inglese(s.get("wiki") or s["nome"])
        for q in dict.fromkeys(x for x in (s.get("cerca_immagine"), inglese, s["nome"], f"{inglese} panorama") if x):
            trovati = []
            for prova in range(3):  # Commons a volte risponde vuoto sotto carico: si riprova
                try:
                    trovati = cerca_wikimedia(q)
                except Exception as e:
                    print(f"    ricerca '{q}' fallita: {str(e)[:80]}")
                if trovati:
                    break
                time.sleep(3 * (prova + 1))
            print(f"    '{q}': {len(trovati)} risultati")
            for x in trovati:
                if x["url"] not in visti and (x.get("larghezza") or 0) >= (x.get("altezza") or 1) * 0.9:
                    visti.add(x["url"])
                    candidati.append(x)
            if len(candidati) >= 6:
                break
        print(f"  {s['nome']}: {len(candidati)} immagini trovate")
        scelta, motivo = (scegli_con_gli_occhi({"descrizione": f"Foto iconica e riconoscibile di {s['nome']}", "cerca": s.get("cerca_immagine")},
                                               candidati, s.get("voce", "")[:200]) if candidati else (None, "nessun candidato"))
        ordine = ([scelta] if scelta else []) + [x for x in candidati if x is not scelta]
        for cand in ordine[:5]:
            if scarica_immagine(cand, dest):
                s["immagine"] = str(dest)
                s["credito"] = f"{cand.get('titolo')} - {cand.get('autore')} ({cand.get('licenza')}) {cand.get('pagina')}"
                print(f"  immagine {s['nome']}: {cand.get('titolo')} [{(motivo if cand is scelta else 'riserva')[:60]}]")
                break
        else:
            print(f"::warning::Nessuna immagine scaricabile per {s['nome']}: uso una scheda grafica")
            scheda = Image.new("RGB", (1600, 1200), (24, 30, 58))
            ImageDraw.Draw(scheda).text((800, 600), s["nome"].upper(), font=font(120), fill=BIANCO, anchor="mm")
            scheda.save(dest)
            s["immagine"] = str(dest)


# ---------- 4) grafica ----------
def font(dim, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, dim)


def sfondo():
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        k = y / H
        d.line([(0, y), (W, y)], fill=(int(10 + 14 * k), int(13 + 10 * k), int(30 + 30 * (1 - abs(k - 0.45) * 1.6))))
    alone = Image.new("RGB", (W, H), (0, 0, 0))
    ImageDraw.Draw(alone).ellipse([W * 0.1, H * 0.12, W * 0.9, H * 0.62], fill=(40, 30, 90))
    img = Image.blend(img, alone.filter(ImageFilter.GaussianBlur(160)), 0.35)
    d = ImageDraw.Draw(img)
    d.polygon([(0, H), (0, H - 170), (140, H - 300), (260, H - 190), (420, H - 330), (600, H - 160), (760, H - 280),
               (900, H - 200), (W, H - 310), (W, H)], fill=(16, 20, 42))
    d.text((W / 2, H - 70), "YtB.Vid. -AI", font=font(30), fill=(90, 100, 140), anchor="mm")
    return img


def testo_adatto(d, testo, dim, larghezza, bold=True, minimo=30):
    while dim > minimo and d.textbbox((0, 0), testo, font=font(dim, bold))[2] > larghezza:
        dim -= 4
    return font(dim, bold)


def chips(d, voci, y, colore, segno):
    """Etichette arrotondate in fila; vanno a capo se non ci stanno."""
    f, x = font(34), 60
    for v in voci:
        t = f"{segno} {v}"
        w = d.textbbox((0, 0), t, font=f)[2] + 44
        if x > 60 and x + w > W - 60:
            x, y = 60, y + 80
        d.rounded_rectangle([x, y, x + w, y + 64], radius=16, fill=(20, 26, 50), outline=colore, width=3)
        d.text((x + 22, y + 32), t, font=f, fill=colore, anchor="lm")
        x += w + 16
    return y + 80 if voci else y


def titoli(d, etichetta, titolo, sotto=None, colore_titolo=BIANCO):
    if etichetta:
        d.text((60, 150), etichetta.upper(), font=font(36), fill=CIANO)
    f = testo_adatto(d, titolo, 104, W - 120)
    d.text((60, 200), titolo, font=f, fill=colore_titolo)
    if sotto:
        d.text((60, 200 + f.size + 22), sotto, font=testo_adatto(d, sotto, 54, W - 120), fill=CIANO)


def cornice(d, colore):
    x0, y0, x1, y1 = CARD
    d.rounded_rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], radius=30, outline=colore, width=5)


def scheda_numeri(d, numeri, y):
    if not numeri:
        return y
    larg = (W - 120 - 20 * (len(numeri) - 1)) / len(numeri)
    for k, n in enumerate(numeri):
        x = 60 + k * (larg + 20)
        d.rounded_rectangle([x, y, x + larg, y + 150], radius=18, fill=(18, 23, 46), outline=(45, 55, 95), width=2)
        d.text((x + 22, y + 34), (n.get("etichetta") or "").upper(), font=testo_adatto(d, (n.get("etichetta") or "").upper(), 28, larg - 40, minimo=18), fill=GRIGIO, anchor="lm")
        v = str(n.get("valore") or "")
        d.text((x + 22, y + 100), v, font=testo_adatto(d, v, 58, larg - 40), fill=ARANCIO, anchor="lm")
    return y + 175


def corona(d, cx, cy, s=60):
    d.polygon([(cx - s, cy + s * 0.5), (cx - s, cy - s * 0.4), (cx - s * 0.5, cy), (cx, cy - s * 0.7), (cx + s * 0.5, cy),
               (cx + s, cy - s * 0.4), (cx + s, cy + s * 0.5)], fill=GIALLO)


def mosaico(percorsi, nomi, destinazione):
    """Griglia 2x2 (o 1+2) con le immagini degli sfidanti e il loro nome."""
    w, h = CARD[2] - CARD[0], CARD[3] - CARD[1]
    img = Image.new("RGB", (w, h), (14, 18, 36))
    n = len(percorsi)
    celle = [(0, 0, w // 2, h // 2), (w // 2, 0, w, h // 2), (0, h // 2, w // 2, h), (w // 2, h // 2, w, h)]
    if n == 3:
        celle = [(0, 0, w, h // 2), (0, h // 2, w // 2, h), (w // 2, h // 2, w, h)]
    for (x0, y0, x1, y1), p, nome in zip(celle, percorsi, nomi):
        im = Image.open(p).convert("RGB")
        cw, ch = x1 - x0 - 8, y1 - y0 - 8
        r = max(cw / im.width, ch / im.height)
        im = im.resize((int(im.width * r) + 1, int(im.height * r) + 1))
        im = im.crop(((im.width - cw) // 2, (im.height - ch) // 2, (im.width - cw) // 2 + cw, (im.height - ch) // 2 + ch))
        img.paste(im, (x0 + 4, y0 + 4))
    d = ImageDraw.Draw(img)
    for (x0, y0, x1, y1), nome in zip(celle, nomi):  # i nomi dopo tutte le foto, cosi' nessuna li copre
        d.text((x0 + 22, y1 - 34), nome.upper(), font=font(40), fill=BIANCO, anchor="lm", stroke_width=6, stroke_fill=(0, 0, 0))
    img.save(destinazione, quality=92)


def pannello(sezione, c, cartella, k):
    """Disegna lo sfondo fisso di una sezione e dice quale immagine scorre nel riquadro."""
    img = sfondo()
    d = ImageDraw.Draw(img)
    sf = c["sfidanti"]
    vincitore = next((s for s in sf if s["nome"].lower() == c["verdetto"]["vincitore"].lower()), sf[-1])
    tipo = sezione["tipo"]
    if tipo == "gancio":
        titoli(d, None, c["gancio"]["scritta"], c["gancio"].get("sotto"), GIALLO)
        cornice(d, GIALLO)
        immagine = vincitore["immagine"]
    elif tipo == "sfida":
        titoli(d, "La sfida", c["sfida"].get("domanda") or c["sfida"]["scritta"])
        cornice(d, CIANO)
        immagine = cartella / "mosaico.jpg"
        chips(d, c["sfida"].get("criteri", [])[:3], CARD[3] + 40, CIANO, "✓")
    elif tipo == "sfidante":
        s = sf[sezione["indice"]]
        col = COLORI_SFIDANTI[sezione["indice"] % 4]
        titoli(d, f"Sfidante {sezione['indice'] + 1} di {len(sf)}", s["nome"].upper())
        cornice(d, col)
        immagine = s["immagine"]
        y = scheda_numeri(d, s.get("numeri", []), CARD[3] + 30)
        y = chips(d, s.get("pro", [])[:1], y, VERDE, "✓")
        chips(d, s.get("contro", [])[:1], y - 6, ROSSO, "✗")
    elif tipo == "verdetto":
        corona(d, W - 150, 215)
        titoli(d, "Il verdetto", vincitore["nome"].upper(), None, GIALLO)
        cornice(d, GIALLO)
        immagine = vincitore["immagine"]
        y = CARD[3] + 40
        for p in c["verdetto"].get("punti", [])[:2]:
            d.text((60, y + 30), "•  " + p, font=testo_adatto(d, "•  " + p, 46, W - 120), fill=BIANCO, anchor="lm")
            y += 72
    else:  # domanda
        titoli(d, None, c["domanda"]["scritta"], "Scrivilo nei commenti", BIANCO)
        cornice(d, CIANO)
        immagine = cartella / "mosaico.jpg"
    p = cartella / f"pannello_{k:02d}.png"
    img.save(p)
    return p, Path(immagine)


def clip_sezione(pannello_png, immagine, secondi, uscita, zoom_dentro):
    cw, ch = CARD[2] - CARD[0], CARD[3] - CARD[1]
    fermo = Path(immagine).name == "mosaico.jpg"  # il mosaico non scorre: i nomi ai bordi resterebbero tagliati
    gw, gh = (cw, ch) if fermo else (int(cw * 1.14), int(ch * 1.14))
    x = "0" if fermo else (f"(iw-{cw})*t/{secondi:.3f}" if zoom_dentro else f"(iw-{cw})*(1-t/{secondi:.3f})")
    ff("-loop", "1", "-t", f"{secondi:.3f}", "-i", str(pannello_png), "-loop", "1", "-t", f"{secondi:.3f}", "-i", str(immagine),
       "-filter_complex",
       f"[1:v]scale={gw}:{gh}:force_original_aspect_ratio=increase,crop={gw}:{gh},crop={cw}:{ch}:'{x}':'(ih-{ch})/2',"
       f"eq=contrast=1.05:saturation=1.1[c];[0:v][c]overlay={CARD[0]}:{CARD[1]},fps={FPS},format=yuv420p,"
       f"fade=t=in:st=0:d=0.18",
       "-t", f"{secondi:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-an", str(uscita))


# ---------- 5) voce, tempi, montaggio ----------
def sezioni(c):
    out = [{"tipo": "gancio", "voce": c["gancio"]["voce"]}, {"tipo": "sfida", "voce": c["sfida"]["voce"]}]
    out += [{"tipo": "sfidante", "indice": i, "voce": s["voce"]} for i, s in enumerate(c["sfidanti"])]
    out += [{"tipo": "verdetto", "voce": c["verdetto"]["voce"]}, {"tipo": "domanda", "voce": c["domanda"]["voce"]}]
    return out


def mixa(voce_mp3, secondi, tagli, cartella, uscita, umore="tensione"):
    brani = sorted((Path("musica") / umore).glob("*.mp3")) or sorted(Path("musica").glob("*/*.mp3"))
    whoosh = effetto("whoosh", cartella)
    ingressi, n = ["-i", str(voce_mp3)], 1
    filtri = ["[0:a]aformat=channel_layouts=stereo,highpass=f=70,acompressor=threshold=-20dB:ratio=3:makeup=3,asplit=2[v][vk]"]
    mix = ["[v]"]
    if brani:
        brano = random.Random(str(voce_mp3)).choice(brani)
        ingressi += ["-stream_loop", "-1", "-i", str(brano)]
        n += 1
        filtri.append(f"[1:a]aformat=channel_layouts=stereo,volume=0.22,atrim=0:{secondi:.3f}[m];[m][vk]sidechaincompress=threshold=0.04:ratio=8:attack=20:release=400[md]")
        mix.append("[md]")
    else:
        filtri.append("[vk]anullsink")
    for i, t in enumerate(tagli):
        ingressi += ["-i", str(whoosh)]
        filtri.append(f"[{n + i}:a]aformat=channel_layouts=stereo,volume=0.55,adelay={int(max(0, t - 0.15) * 1000)}|{int(max(0, t - 0.15) * 1000)}[w{i}]")
        mix.append(f"[w{i}]")
    filtri.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,apad,atrim=0:{secondi:.3f},alimiter=limit=0.8,asetpts=N/SR/TB[a]")
    ff(*ingressi, "-filter_complex", ";".join(filtri), "-map", "[a]", "-ar", "48000", str(uscita))


def controlla_sottotitoli(video, parole, campioni=8, altezza=0.86):
    """Legge i sottotitoli dai fotogrammi (OCR) nel momento in cui ogni parola viene detta: devono corrispondere."""
    from difflib import SequenceMatcher
    if not shutil.which("tesseract"):
        print("  (tesseract assente: controllo dei sottotitoli saltato)")
        return
    lunghe = [p for p in parole if len(re.sub(r"\W", "", p["parola"])) >= 6]
    scelte = lunghe[:: max(1, len(lunghe) // campioni)][:campioni]
    lette = giuste = 0
    for p in scelte:
        img = Path(video).with_suffix(f".{len(str(p['da']))}.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{p['da'] + 0.12:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", f"crop={W}:300:0:{int(H * altezza) - 150},negate,format=gray", str(img)], check=True)
        testo = subprocess.run(["tesseract", str(img), "-", "--psm", "6", "-l", "ita"], capture_output=True, text=True).stdout.upper()
        img.unlink()
        parole_lette = re.findall(r"[A-ZÀ-Ü']{3,}", testo)
        if not parole_lette:
            continue
        lette += 1
        cercata = re.sub(r"[^A-ZÀ-Ü']", "", p["parola"].upper())
        if max(SequenceMatcher(None, cercata, x).ratio() for x in parole_lette) >= 0.7:
            giuste += 1
        else:
            print(f"    a {p['da']:.1f}s si dice '{p['parola']}' ma a schermo c'e': {' '.join(parole_lette)[:60]}")
    print(f"  sottotitoli: {giuste} giusti su {lette} letti")
    if lette >= 3 and giuste / lette < 0.5:
        sys.exit(f"ERRORE: sottotitoli fuori tempo ({giuste} giusti su {lette} controllati)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tema", required=True)
    ap.add_argument("--sfidanti", default="", help="nomi separati da |  (vuoto = li sceglie l'AI)")
    ap.add_argument("--parole", type=int, default=190)
    ap.add_argument("--uscita", default="")
    a = ap.parse_args()
    nome = a.uscita or slug(a.tema)
    cartella = Path("output") / "confronti" / nome
    lavoro = cartella / "_lavoro"
    lavoro.mkdir(parents=True, exist_ok=True)

    print("1) Sfidanti e fonti")
    sfidanti = [{"nome": x.strip(), "wiki": x.strip()} for x in a.sfidanti.split("|") if x.strip()] or scegli_sfidanti(a.tema)
    fonti = raccogli_fonti(sfidanti)

    print("2) Copione (solo numeri presenti nelle fonti)")
    copione_file = cartella / "copione.json"
    c = scrivi_copione(a.tema, fonti, a.parole)
    pulisci_schede(c, fonti)
    c["fonti"] = [{"nome": f["nome"], "titolo": f["titolo"], "url": f["url"]} for f in fonti]
    scrivi_json(copione_file, c)

    print("3) Immagini")
    immagini(c, lavoro)
    mosaico([s["immagine"] for s in c["sfidanti"]], [s["nome"] for s in c["sfidanti"]], lavoro / "mosaico.jpg")

    print("4) Voce")
    sez = sezioni(c)
    testo = " ".join(s["voce"].strip() for s in sez)
    voce_mp3 = cartella / "voce.mp3"
    impronta = hashlib.sha1((GEMINI_VOCE + testo).encode()).hexdigest()[:12]
    file_impronta = cartella / "voce.impronta"
    gia_fatta = voce_mp3.exists() and file_impronta.exists() and file_impronta.read_text() == impronta
    if not gia_fatta:  # stesso testo = stessa voce: non si spende quota due volte
        salva_mp3(gemini_tts(testo, GEMINI_VOCE), voce_mp3)
        file_impronta.write_text(impronta)
    allineamento = tempi_ascoltati(voce_mp3, testo) or tempi_stimati(testo, durata_mp3(voce_mp3))
    parole = parole_da_caratteri(allineamento, 0.0)
    durata_voce = durata_mp3(voce_mp3)
    totale = round(durata_voce + 1.2, 3)
    # inizio di ogni sezione = prima parola della sezione
    indice, inizi = 0, []
    for s in sez:
        inizi.append(parole[min(indice, len(parole) - 1)]["da"] if indice else 0.0)
        indice += len(s["voce"].split())
    confini = [max(0.0, x - 0.12) if k else 0.0 for k, x in enumerate(inizi)] + [totale]
    print(f"  voce {durata_voce:.1f}s, {len(parole)} parole, riconosciute: {allineamento.get('parole_riconosciute', 'stimate')}")

    print("5) Montaggio")
    pezzi = []
    for k, s in enumerate(sez):
        secondi = round(confini[k + 1] - confini[k], 3)
        png, img = pannello(s, c, lavoro, k)
        out = lavoro / f"pezzo_{k:02d}.mp4"
        clip_sezione(png, img, secondi, out, zoom_dentro=k % 2 == 0)
        pezzi.append(out)
    elenco = lavoro / "elenco.txt"
    elenco.write_text("".join(f"file '{p.resolve()}'\n" for p in pezzi))
    muto = lavoro / "muto.mp4"
    ff("-f", "concat", "-safe", "0", "-i", str(elenco), "-vf", f"setpts=N/{FPS}/TB,fps={FPS},format=yuv420p",
       "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-an", str(muto))
    controlla_video(muto, totale, "immagini del confronto")
    audio = lavoro / "audio.wav"
    mixa(voce_mp3, totale, confini[1:-1], lavoro, audio)
    controlla_audio(audio, totale, "audio del confronto")
    ass = lavoro / "sub.ass"
    sottotitoli_ass(parole, 0.0, 1.0, None, ass)
    ass.write_text(ass.read_text(encoding="utf-8").replace(f"\\pos({W // 2},{int(H * 0.68)})", f"\\pos({W // 2},{int(H * 0.86)})")
                   .replace("Style: Sub,DejaVu Sans,92", "Style: Sub,DejaVu Sans,78"), encoding="utf-8")
    finale = cartella / "short.mp4"
    ff("-i", str(muto), "-i", str(audio), "-filter_complex", f"[0:v]setpts=N/{FPS}/TB,ass={ass},format=yuv420p[v]",
       "-map", "[v]", "-map", "1:a", "-t", f"{totale:.3f}", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast",
       "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(finale))
    controlla_video(finale, totale, "Short a confronto")
    controlla_audio(finale, totale, "Short a confronto")
    controlla_sottotitoli(finale, parole)
    scrivi_json(cartella / "tempi.json", {"parole": parole, "confini": confini})

    print("6) Copertina e testi")
    foto = lavoro / "fotogramma.jpg"
    ff("-ss", f"{min(1.0, totale / 2):.2f}", "-i", str(finale), "-frames:v", "1", "-q:v", "2", str(foto))
    copertina(foto, c.get("testo_copertina") or c["gancio"]["scritta"], cartella / "copertina.jpg")
    crediti = [s["credito"] for s in c["sfidanti"] if s.get("credito")]
    descrizione = (c.get("descrizione", "") + "\n\nFonti:\n" + "\n".join(f"- {f['titolo']}: {f['url']}" for f in c["fonti"])
                   + ("\n\nImmagini (Wikimedia Commons):\n" + "\n".join(f"- {x}" for x in crediti) if crediti else "")
                   + "\n\nVoce sintetica generata con AI.\n\n" + " ".join(c.get("hashtag", [])))
    info = {"titolo": c["titolo"], "descrizione": descrizione, "hashtag": c.get("hashtag", []), "durata": totale,
            "sfidanti": [s["nome"] for s in c["sfidanti"]], "vincitore": c["verdetto"]["vincitore"], "tema": a.tema}
    scrivi_json(cartella / "info.json", info)
    (cartella / "short.md").write_text(f"# {c['titolo']}\n\n**Durata:** {totale:.0f} s\n\n**Descrizione:**\n\n{descrizione}\n", encoding="utf-8")
    scrivi_json(copione_file, c)
    shutil.rmtree(lavoro, ignore_errors=True)
    print(f"\nFatto: {finale} ({totale:.1f}s) - {c['titolo']}")


if __name__ == "__main__":
    main()
