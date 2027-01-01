#!/usr/bin/env python3
"""YtB.Vid. -AI - motore "documentario da Netflix".

Invece di foto con lo zoom lento, il video e' un unico grande tavolo scuro (mappa sullo sfondo, documenti,
foto con etichette, numeri, grafici) su cui la camera scivola con un movimento continuo, senza tagli.
Le animazioni (cerchio rosso che si disegna, contatori, collegamenti, linea del tempo) sono disegnate fotogramma
per fotogramma. Tutto e' costruito con il codice: nessun generatore video AI.

Uso dal Montatore:
    from motion import gira
    gira(spec, cartella_immagini, "uscita.mp4")
spec = {"durata": 34.0, "luogo": {"lon": 12.33, "lat": 45.44, "km": 900},
        "riprese": [{"tipo": "anno" | "foto" | "documento" | "numero" | "collegamenti" | "grafico" | "frase", "da": 0, "a": 4, ...}]}
"""
import gzip
import json
import math
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OW, OH, FPS = 1920, 1080, 30
RADICE = Path(__file__).resolve().parent.parent
FONT_DIR = RADICE / "fonts"
F_SERIF = str(FONT_DIR / "EBGaramond.ttf")
F_MONO = str(FONT_DIR / "IBMPlexMono-Medium.ttf")
F_MACCHINA = str(FONT_DIR / "SpecialElite.ttf")
F_TITOLO = str(FONT_DIR / "Oswald.ttf")
TERRE = RADICE / "dati" / "mappe" / "terre.geojson.gz"

SFONDO = (14, 17, 20)            # RGB del tavolo
TERRA = (28, 38, 40)
COSTA = (62, 82, 84)
ROSSO = (226, 58, 52)
CREMA = (233, 226, 208)
BIANCO = (236, 238, 240)
GRIGIO = (140, 150, 155)


@lru_cache(maxsize=64)
def font(percorso, dim):
    return ImageFont.truetype(percorso, dim)


def rgb2bgr(c):
    return (c[2], c[1], c[0])


def ease(t):
    t = min(1.0, max(0.0, t))
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


# ---------- mappa ----------
@lru_cache(maxsize=1)
def terre():
    with gzip.open(TERRE, "rt", encoding="utf-8") as f:
        dati = json.load(f)
    poligoni = []
    for feat in dati["features"]:
        g = feat["geometry"]
        parti = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for poli in parti:
            for anello in poli[:1]:
                a = np.array(anello, dtype=np.float64)
                poligoni.append((a, a[:, 0].min(), a[:, 0].max(), a[:, 1].min(), a[:, 1].max()))
    return poligoni


class Proiezione:
    """Lon/lat -> pixel del tavolo (equirettangolare corretta per la latitudine)."""

    def __init__(self, lon0, lat0, km_larghezza, larghezza_px, cx, cy):
        self.lon0, self.lat0, self.cx, self.cy = lon0, lat0, cx, cy
        self.k = math.cos(math.radians(lat0))
        self.px_km = larghezza_px / km_larghezza
        self.px_per_grado = 111.32 * self.px_km

    def __call__(self, lon, lat):
        return (self.cx + (lon - self.lon0) * 111.32 * self.k * self.px_km, self.cy - (lat - self.lat0) * 111.32 * self.px_km)

    def lonlat(self, x, y):
        return (self.lon0 + (x - self.cx) / (111.32 * self.k * self.px_km), self.lat0 - (y - self.cy) / (111.32 * self.px_km))


def disegna_mappa(tavolo, pr):
    h, w = tavolo.shape[:2]
    lon_a, lat_b = pr.lonlat(0, h)
    lon_b, lat_a = pr.lonlat(w, 0)
    strato = np.zeros_like(tavolo)
    for a, x0, x1, y0, y1 in terre():
        if x1 < lon_a - 1 or x0 > lon_b + 1 or y1 < lat_b - 1 or y0 > lat_a + 1:
            continue
        xs, ys = pr(a[:, 0], a[:, 1])
        pts = np.stack([xs, ys], axis=1).astype(np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(strato, [pts], rgb2bgr(TERRA), lineType=cv2.LINE_AA)
        cv2.polylines(strato, [pts], True, rgb2bgr(COSTA), 3, lineType=cv2.LINE_AA)
    maschera = strato.any(axis=2)
    tavolo[maschera] = strato[maschera]
    # reticolo geografico leggero
    passo = 1.0 if pr.px_per_grado > 300 else 5.0
    lon = math.floor(lon_a / passo) * passo
    while lon < lon_b:
        x = int(pr(lon, pr.lat0)[0])
        cv2.line(tavolo, (x, 0), (x, h), (30, 34, 36), 1, cv2.LINE_AA)
        lon += passo
    lat = math.floor(lat_b / passo) * passo
    while lat < lat_a:
        y = int(pr(pr.lon0, lat)[1])
        cv2.line(tavolo, (0, y), (w, y), (30, 34, 36), 1, cv2.LINE_AA)
        lat += passo


# ---------- tavolo virtuale: si disegnano solo i pezzi che la camera guarda ----------
class Tavolo:
    """Un tavolo anche lunghissimo senza occupare memoria: gli elementi stanno su disco e la mappa
    si disegna a riquadri di 2048 px solo quando la camera ci passa sopra."""
    T = 2048

    def __init__(self, w, h, pr, cartella):
        self.w, self.h, self.pr, self.dir = w, h, pr, Path(cartella)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.el, self._riquadri, self._immagini = [], {}, {}

    def aggiungi(self, img, x, y):
        a = np.array(img)
        p = self.dir / f"el{len(self.el):03d}.png"
        Image.fromarray(a).save(p)
        self.el.append((p, int(x), int(y), a.shape[1], a.shape[0]))

    def _immagine(self, p):
        if p not in self._immagini:
            if len(self._immagini) > 8:
                self._immagini.pop(next(iter(self._immagini)))
            self._immagini[p] = np.array(Image.open(p).convert("RGBA"))
        return self._immagini[p]

    def riquadro(self, tx, ty):
        chiave = (tx, ty)
        if chiave not in self._riquadri:
            if len(self._riquadri) > 20:
                self._riquadri.pop(next(iter(self._riquadri)))
            T = self.T
            r = np.full((T, T, 3), rgb2bgr(SFONDO), dtype=np.uint8)
            pr = Proiezione.__new__(Proiezione)
            pr.__dict__.update(self.pr.__dict__)
            pr.cx, pr.cy = self.pr.cx - tx * T, self.pr.cy - ty * T
            disegna_mappa(r, pr)
            for p, x, y, w, h in self.el:
                if x < (tx + 1) * T and x + w > tx * T and y < (ty + 1) * T and y + h > ty * T:
                    incolla(r, self._immagine(p), x - tx * T, y - ty * T)
            self._riquadri[chiave] = r
        return self._riquadri[chiave]

    def regione(self, x0, y0, x1, y1):
        T = self.T
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        out = np.full((y1 - y0, x1 - x0, 3), rgb2bgr(SFONDO), dtype=np.uint8)
        for ty in range(max(0, y0 // T), min((self.h - 1) // T, (y1 - 1) // T) + 1):
            for tx in range(max(0, x0 // T), min((self.w - 1) // T, (x1 - 1) // T) + 1):
                r = self.riquadro(tx, ty)
                ax0, ay0 = max(x0, tx * T), max(y0, ty * T)
                ax1, ay1 = min(x1, (tx + 1) * T), min(y1, (ty + 1) * T)
                if ax1 > ax0 and ay1 > ay0:
                    out[ay0 - y0:ay1 - y0, ax0 - x0:ax1 - x0] = r[ay0 - ty * T:ay1 - ty * T, ax0 - tx * T:ax1 - tx * T]
        return out


# ---------- elementi disegnati sul tavolo ----------
def incolla(tavolo, img_rgba, x, y):
    """Incolla un'immagine RGBA sul tavolo BGR alla posizione x,y (angolo in alto a sinistra)."""
    if isinstance(tavolo, Tavolo):
        tavolo.aggiungi(img_rgba, x, y)
        return
    a = np.asarray(img_rgba)
    h, w = a.shape[:2]
    x, y = int(x), int(y)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(tavolo.shape[1], x + w), min(tavolo.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return
    pezzo = a[y0 - y:y1 - y, x0 - x:x1 - x]
    alfa = pezzo[:, :, 3:4].astype(np.float32) / 255
    dest = tavolo[y0:y1, x0:x1].astype(np.float32)
    tavolo[y0:y1, x0:x1] = (dest * (1 - alfa) + pezzo[:, :, 2::-1].astype(np.float32) * alfa).astype(np.uint8)


def con_ombra(img, raggio=40, opacita=170, rotazione=0.0):
    m = raggio * 2
    tela = Image.new("RGBA", (img.width + m * 2, img.height + m * 2), (0, 0, 0, 0))
    ombra = Image.new("RGBA", tela.size, (0, 0, 0, 0))
    ImageDraw.Draw(ombra).rectangle([m + 18, m + 26, m + img.width + 18, m + img.height + 26], fill=(0, 0, 0, opacita))
    tela = Image.alpha_composite(tela, ombra.filter(ImageFilter.GaussianBlur(raggio)))
    tela.alpha_composite(img.convert("RGBA"), (m, m))
    if rotazione:
        tela = tela.rotate(rotazione, resample=Image.BICUBIC, expand=True)
    return tela, m


def carta(w, h, seme=1):
    rng = np.random.default_rng(seme)
    base = np.full((h, w, 3), CREMA, dtype=np.float32)
    base += rng.normal(0, 6, (h, w, 1))
    grana = cv2.GaussianBlur(rng.normal(0, 14, (h // 8 + 1, w // 8 + 1)).astype(np.float32), (0, 0), 3)
    base += cv2.resize(grana, (w, h))[:, :, None]
    yy, xx = np.mgrid[0:h, 0:w]
    bordo = np.minimum.reduce([xx, yy, w - xx, h - yy]).astype(np.float32)
    base *= (0.82 + 0.18 * np.clip(bordo / 120, 0, 1))[:, :, None]
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8)).convert("RGBA")


def a_capo(testo, f, larghezza, d):
    righe, riga = [], ""
    for parola in testo.split():
        prova = (riga + " " + parola).strip()
        if d.textlength(prova, font=f) > larghezza and riga:
            righe.append(riga)
            riga = parola
        else:
            riga = prova
    if riga:
        righe.append(riga)
    return righe


def documento(r, seme):
    """Foglio d'epoca: intestazione, titolo, testo; restituisce l'immagine e il riquadro della frase da cerchiare."""
    w, h = 1500, 1050
    img = carta(w, h, seme)
    d = ImageDraw.Draw(img)
    y = 70
    if r.get("intestazione"):
        f = font(F_SERIF, 44)
        d.text((w / 2, y), r["intestazione"].upper(), font=f, fill=(60, 55, 50), anchor="mt")
        y += 70
        d.line([(120, y), (w - 120, y)], fill=(90, 85, 78), width=2)
        y += 40
    f = font(F_SERIF, 92)
    for riga in a_capo((r.get("titolo") or "").upper(), f, w - 220, d):
        d.text((w / 2, y), riga, font=f, fill=(28, 26, 24), anchor="mt")
        y += 100
    y += 30
    # regola: niente testo di riempimento leggibile. Il corpo e' fatto di righe grigie tenui,
    # leggibile resta solo la frase che la voce sta dicendo (quella che verra' cerchiata)
    f = font(F_MACCHINA, 58)
    frase = (r.get("evidenzia") or "").strip()
    rng = np.random.default_rng(seme)
    righe = max(5, min(8, (h - y - 90) // 74))
    pos_frase = int(rng.integers(1, max(2, righe - 1))) if frase else -1
    riquadro = None
    for k in range(righe):
        if k == pos_frase:
            testo = a_capo(frase, f, w - 260, d)[0]
            d.text((130, y - 6), testo, font=f, fill=(30, 27, 24))
            x1 = 130 + d.textlength(testo, font=f)
            riquadro = (110, y - 16, x1 + 20, y + 66)
        else:
            lung = (w - 260) * (rng.uniform(0.55, 0.98) if k < righe - 1 else rng.uniform(0.3, 0.6))
            d.rounded_rectangle([130, y + 18, 130 + lung, y + 34], radius=8, fill=(178, 170, 158))
        y += 74
    return img, riquadro


def foto_incorniciata(percorso, larghezza=1700):
    im = Image.open(percorso).convert("RGB")
    r = larghezza / im.width
    im = im.resize((larghezza, int(im.height * r)), Image.LANCZOS)
    if im.height > larghezza * 0.75:
        im = im.crop((0, (im.height - int(larghezza * 0.66)) // 2, larghezza, (im.height + int(larghezza * 0.66)) // 2))
    a = np.array(im).astype(np.float32)
    grigio = a.mean(axis=2, keepdims=True)
    a = grigio * 0.55 + a * 0.45                     # colori spenti, da archivio
    a = (a - 128) * 1.12 + 128
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    bordo = 26
    tela = Image.new("RGBA", (im.width + bordo * 2, im.height + bordo * 2), (226, 224, 216, 255))
    tela.paste(im, (bordo, bordo))
    return tela


def etichetta_png(testo, dim=52):
    f = font(F_MONO, dim)
    w = int(f.getlength(testo.upper())) + 36
    img = Image.new("RGBA", (w, dim + 26), (12, 14, 16, 225))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w - 1, dim + 25], outline=(210, 214, 218, 200), width=2)
    d.text((18, 13), testo.upper(), font=f, fill=BIANCO)
    return np.array(img)


# ---------- impaginazione del tavolo ----------
def unisci_citta_vicine(riprese, soglia_km=3.0):
    """Lo stesso posto con due nomi ('Firenze' e 'Firenze UNESCO') dava due pallini sovrapposti e scritte
    accavallate ('FIRENZE UNESCO (o) FIRENZE'): i punti a meno di soglia_km prendono un nome solo (il piu' corto)."""
    gruppi = []  # [nome scelto, lon, lat]
    for r in riprese:
        for c in r.get("citta", []) or []:
            if not c.get("nome"):
                continue
            for g in gruppi:
                dx = (c["lon"] - g[1]) * 111.32 * math.cos(math.radians(c["lat"]))
                dy = (c["lat"] - g[2]) * 111.32
                if math.hypot(dx, dy) < soglia_km:
                    if len(c["nome"]) < len(g[0]):
                        g[0] = c["nome"]
                    break
            else:
                gruppi.append([c["nome"], c["lon"], c["lat"]])
    for r in riprese:
        visti = set()
        nuove = []
        for c in r.get("citta", []) or []:
            if c.get("nome"):
                for g in gruppi:
                    dx = (c["lon"] - g[1]) * 111.32 * math.cos(math.radians(c["lat"]))
                    if math.hypot(dx, (c["lat"] - g[2]) * 111.32) < soglia_km:
                        c["nome"], c["lon"], c["lat"] = g[0], g[1], g[2]
                        break
                if c["nome"] in visti:
                    continue
                visti.add(c["nome"])
            nuove.append(c)
        if "citta" in r:
            r["citta"] = nuove


def impagina(spec, cartella):
    cartella = Path(cartella)
    riprese = spec["riprese"]
    luogo = dict(spec.get("luogo") or {"lon": 12.3, "lat": 45.4})
    unisci_citta_vicine(riprese)
    if not luogo.get("km"):
        # scala scelta dalle citta' usate: abbastanza vicina da separarle, abbastanza larga da dare contesto
        citta = [c for r in riprese for c in r.get("citta", [])] or [luogo]
        lons, lats = [c["lon"] for c in citta], [c["lat"] for c in citta]
        km = max((max(lons) - min(lons)) * 111.32 * math.cos(math.radians(luogo["lat"])), (max(lats) - min(lats)) * 111.32)
        luogo["km"] = min(1500, max(8, km * 5))
    # posizione degli elementi lungo un percorso a zig-zag (la camera scorre sempre nella stessa direzione)
    # la mappa sta nella fascia alta del tavolo (citta' principale in alto a sinistra),
    # documenti, foto e numeri scorrono nella fascia bassa: cosi' non coprono mai le citta'
    passo_x, onda = 2300, [0, -380, 260, -200, 380, -300]
    x, k = 3400, 0
    for r in riprese:
        if r["tipo"] in ("anno", "collegamenti"):
            continue
        r["_centro"] = (x, 4300 + onda[k % len(onda)])
        x += passo_x
        k += 1
    larghezza = max(x + 2500, 9000)
    pr = Proiezione(luogo["lon"], luogo["lat"], luogo.get("km", 900) * 9000 / 4000, 9000, 2000, 1500)
    tavolo = Tavolo(larghezza, 5600, pr, Path(cartella) / "_tavolo")
    # nomi delle citta': scritti una volta sola (rossi se una ripresa le evidenzia)
    nomi = {}
    for r in riprese:
        for c in r.get("citta", []):
            nomi[c["nome"]] = nomi.get(c["nome"], False) or (r["tipo"] == "anno" and c.get("evidenzia", True))
    occupati = []
    for nome_c, rosso in nomi.items():
        c = next(c for r in riprese for c in r.get("citta", []) if c["nome"] == nome_c)
        px, py = pr(c["lon"], c["lat"])
        f = font(F_MONO, 42)
        lw, lh = int(f.getlength(nome_c.upper())) + 10, 60
        # prova a destra, a sinistra, sopra, sotto: la prima posizione libera
        for dx, dy in ((34, -38), (-lw - 34, -38), (-lw / 2, -110), (-lw / 2, 40), (34, -110), (34, 40)):
            rett = (px + dx, py + dy, px + dx + lw, py + dy + lh)
            if not any(rett[0] < o[2] and rett[2] > o[0] and rett[1] < o[3] and rett[3] > o[1] for o in occupati):
                break
        occupati.append(rett)
        lab = Image.new("RGBA", (lw + 20, 80), (0, 0, 0, 0))
        ImageDraw.Draw(lab).text((0, 10), nome_c.upper(), font=f, fill=(*(ROSSO if rosso else GRIGIO), 255))
        incolla(tavolo, lab, rett[0], rett[1])
    for k, r in enumerate(riprese):
        t = r["tipo"]
        if t in ("anno", "collegamenti"):
            citta = r.get("citta") or [{"nome": luogo.get("nome", ""), "lon": luogo["lon"], "lat": luogo["lat"]}]
            r["_punti"] = [(c, pr(c["lon"], c["lat"])) for c in citta]
            xs = [p[0] for _, p in r["_punti"]]
            ys = [p[1] for _, p in r["_punti"]]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            larg = max(1500, (max(xs) - min(xs)) * 2.2, (max(ys) - min(ys)) * 2.2 * 16 / 9)
            r["_vista"] = (cx, cy, larg)
            if t == "anno" and r.get("anno"):
                r["_anno_png"] = testo_png(" ".join(str(r.get("anno", ""))), F_SERIF, 200, BIANCO)
            continue
        cx, cy = r["_centro"]
        if t == "foto":
            img, m = con_ombra(foto_incorniciata(cartella / r["file"]), rotazione=r.get("rotazione", (k % 3 - 1) * 1.2))
            incolla(tavolo, img, cx - img.width / 2, cy - img.height / 2)
            r["_vista"] = (cx, cy, img.width * 1.05)
            # le etichette indicano punti della foto (x,y tra 0 e 1)
            fw, fh = img.width - 2 * m, img.height - 2 * m
            # etichette con un punto preciso (x,y tra 0 e 1) hanno filo e pallino; senza punto diventano didascalie
            r["_etichette"] = []
            for j, e in enumerate(r.get("etichette", [])[:3]):
                if e.get("x") is not None and e.get("y") is not None:
                    r["_etichette"].append((etichetta_png(e["testo"]), (cx - fw / 2 + e["x"] * fw, cy - fh / 2 + e["y"] * fh), False))
                else:
                    r["_etichette"].append((etichetta_png(e["testo"]), (cx - fw / 2 + 40, cy + fh / 2 - 80 - j * 100), True))
        elif t == "documento":
            doc, riq = documento(r, k + 3)
            img, m = con_ombra(doc, rotazione=r.get("rotazione", -1.5 if k % 2 else 1.2))
            ox, oy = cx - img.width / 2, cy - img.height / 2
            incolla(tavolo, img, ox, oy)
            rot = math.radians(r.get("rotazione", -1.5 if k % 2 else 1.2))
            # centro della frase dopo la rotazione (attorno al centro del foglio)
            fx, fy = (riq[0] + riq[2]) / 2 - doc.width / 2, (riq[1] + riq[3]) / 2 - doc.height / 2
            r["_cerchio"] = (cx + fx * math.cos(rot) + fy * math.sin(rot), cy - fx * math.sin(rot) + fy * math.cos(rot),
                             (riq[2] - riq[0]) / 2 + 10, (riq[3] - riq[1]) / 2 + 14, -math.degrees(rot))
            r["_vista"] = (cx, cy, img.width * 1.08)
        elif t in ("numero", "frase"):
            r["_vista"] = (cx, cy, 2100)
            if t == "frase":
                f = font(F_SERIF, 190)
                d0 = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
                righe = a_capo(r.get("testo", ""), f, 1800, d0)
                img = Image.new("RGBA", (1900, 230 * len(righe) + 80), (0, 0, 0, 0))
                d = ImageDraw.Draw(img)
                for i, riga in enumerate(righe):
                    d.text((950, 20 + i * 230), riga, font=f, fill=BIANCO, anchor="mt")
                d.line([(950 - 160, 230 * len(righe) + 50), (950 + 160, 230 * len(righe) + 50)], fill=(*ROSSO, 255), width=8)
                incolla(tavolo, img, cx - 950, cy - img.height / 2)
        elif t == "grafico":
            r["_vista"] = (cx, cy, 2300)
            gw, gh = 1700, 820
            x0, y0 = cx - gw / 2, cy - gh / 2
            assi = Image.new("RGBA", (gw + 4, gh + 4), (0, 0, 0, 0))
            ImageDraw.Draw(assi).line([(1, 0), (1, gh), (gw, gh)], fill=(78, 74, 70, 255), width=2)
            incolla(tavolo, assi, x0, y0)
            p = r.get("punti") or [[0, 0], [1, 1]]
            xs, ys = [a for a, _ in p], [b for _, b in p]
            r["_linea"] = [(x0 + (a - min(xs)) / ((max(xs) - min(xs)) or 1) * gw, y0 + gh - (b - min(ys)) / ((max(ys) - min(ys)) or 1) * gh * 0.92) for a, b in p]
            lab = Image.new("RGBA", (1700, 70), (0, 0, 0, 0))
            ImageDraw.Draw(lab).text((0, 0), (r.get("etichetta") or "").upper(), font=font(F_MONO, 44), fill=(*GRIGIO, 255))
            incolla(tavolo, lab, x0, y0 - 90)
    return tavolo


# ---------- camera ----------
DERIVA, SPINTA = 0.06, 0.07


def mano_libera(t):
    """Leggero tremolio da camera a mano (pixel dello schermo), somma di onde lente non periodiche."""
    dx = 2.6 * math.sin(t * 2.31) + 1.4 * math.sin(t * 4.47 + 1.3) + 0.6 * math.sin(t * 9.1 + 0.4)
    dy = 2.2 * math.sin(t * 1.93 + 2.1) + 1.2 * math.sin(t * 5.03 + 0.7) + 0.5 * math.sin(t * 8.3 + 2.6)
    return dx, dy


def piano_camera(riprese, durata):
    """Un unico movimento continuo: in ogni ripresa la camera spinge piano in avanti e scivola gia' verso la
    successiva (non si ferma mai), poi un passaggio ammorbidito ad arco porta alla ripresa dopo."""
    chiavi = [(r["da"], r["a"], r["_vista"][0], r["_vista"][1], OW / r["_vista"][2]) for r in riprese]

    def dentro(i, t):
        da, a, cx, cy, z = chiavi[i]
        nx, ny = (chiavi[i + 1][2], chiavi[i + 1][3]) if i + 1 < len(chiavi) else (cx, cy)
        u = max(0.0, min(1.0, (t - da) / max(0.1, a - da)))
        # scivola verso la prossima ripresa, ma al massimo di ~90 pixel sullo schermo: il protagonista resta in quadro
        dx, dy = nx - cx, ny - cy
        dist = math.hypot(dx, dy)
        passo = min(dist * DERIVA, 90 / z) / dist if dist > 1 else 0
        return cx + dx * passo * u, cy + dy * passo * u, z * (1 + SPINTA * u)

    def camera(t):
        i = max(0, min(len(chiavi) - 1, next((k for k, c in enumerate(chiavi) if c[0] <= t < c[1]), len(chiavi) - 1)))
        da, a = chiavi[i][0], chiavi[i][1]
        x, y, z = dentro(i, t)
        if i > 0:
            transizione = min(1.3, (a - da) * 0.45)
            u = (t - da) / transizione
            if u < 1:
                px, py, pz = dentro(i - 1, chiavi[i - 1][1])
                e = ease(u)
                arco = 1 - 0.28 * math.sin(math.pi * e)   # si allarga a meta' strada, come una gru
                x, y, z = px + (x - px) * e, py + (y - py) * e, (pz + (z - pz) * e) * arco
        return x, y, z

    def fuoco(t):
        """1 = soggetto a fuoco e resto sfocato; 0 durante i passaggi (li' c'e' il motion blur)."""
        i = max(0, min(len(chiavi) - 1, next((k for k, c in enumerate(chiavi) if c[0] <= t < c[1]), len(chiavi) - 1)))
        da, a = chiavi[i][0], chiavi[i][1]
        transizione = min(1.3, (a - da) * 0.45) if i > 0 else 0
        return ease((t - da - transizione) / 0.6) if i > 0 else ease((t - da) / 0.6)
    camera.fuoco = fuoco
    return camera


# ---------- livelli in sovrimpressione (spazio dello schermo) ----------
def sovrapponi(frame, patch, x, y, alfa_glob=1.0):
    h, w = patch.shape[:2]
    x, y = int(x), int(y)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(OW, x + w), min(OH, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    p = patch[y0 - y:y1 - y, x0 - x:x1 - x]
    a = (p[:, :, 3:4].astype(np.float32) / 255) * alfa_glob
    dst = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = (dst * (1 - a) + p[:, :, 2::-1].astype(np.float32) * a).astype(np.uint8)


def testo_png(testo, percorso, dim, colore, ombra=True):
    f = font(percorso, dim)
    w, h = int(f.getlength(testo)) + 40, int(dim * 1.4) + 20
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if ombra:
        d.text((22, 12), testo, font=f, fill=(0, 0, 0, 160))
    d.text((20, 10), testo, font=f, fill=(*colore, 255))
    return np.array(img)


def linea_tempo(frame, anni, attuale, t):
    """Barra in basso con gli anni del video; il segno rosso scorre fino all'anno della ripresa."""
    if not anni:
        return
    a0, a1 = min(anni), max(anni)
    if a1 == a0:
        a1 = a0 + 1
    x0, x1, y = 260, OW - 260, OH - 62
    cv2.line(frame, (x0, y), (x1, y), (90, 96, 100), 1, cv2.LINE_AA)
    for k in range(41):
        x = int(x0 + (x1 - x0) * k / 40)
        cv2.line(frame, (x, y - (8 if k % 5 == 0 else 4)), (x, y), (90, 96, 100), 1, cv2.LINE_AA)
    xa = x0 + (x1 - x0) * (attuale - a0) / (a1 - a0)
    cv2.line(frame, (int(xa), y - 18), (int(xa), y + 6), rgb2bgr(ROSSO), 2, cv2.LINE_AA)
    sovrapponi(frame, testo_png(str(int(round(attuale))), F_MONO, 34, ROSSO, ombra=False), xa - 46, y + 6)


def dim_numero(r, z):
    """Quanto rimpicciolire il numero perche' entri nello schermo (larghezza del valore finale, zoom compreso)."""
    if "_larghezza" not in r:
        finale = f"{r.get('prefisso', '')}{numero_it(float(r.get('valore', 0)), r.get('valore'))}{r.get('suffisso', '')}"
        r["_larghezza"] = testo_png(finale, F_TITOLO, 220, BIANCO).shape[1]
    sullo_schermo = r["_larghezza"] * z / (OW / 2100)
    return min(1.0, OW * 0.86 / max(1, sullo_schermo))


def numero_it(v, finale):
    """Numero all'italiana; tiene i decimali se il valore finale li ha (0,3 % non diventa 0 %)."""
    finale = float(finale or 0)
    dec = 0 if finale == int(finale) or abs(finale) >= 100 else (1 if abs(finale * 10 - round(finale * 10)) < 1e-6 else 2)
    return f"{v:,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def grana(seme):
    rng = np.random.default_rng(seme)
    return [cv2.GaussianBlur(rng.normal(0, 4, (OH // 2, OW // 2)).astype(np.float32), (0, 0), 0.6) for _ in range(6)]


def vignetta():
    yy, xx = np.mgrid[0:OH, 0:OW].astype(np.float32)
    d = np.sqrt(((xx - OW / 2) / (OW / 2)) ** 2 + ((yy - OH / 2) / (OH / 2)) ** 2)
    return np.clip(1.08 - 0.42 * d ** 2, 0.45, 1.0)[:, :, None]


def maschera_fuoco():
    """Ellisse morbida al centro: il protagonista resta nitido, i bordi vanno fuori fuoco."""
    yy, xx = np.mgrid[0:OH, 0:OW].astype(np.float32)
    d = np.sqrt(((xx - OW / 2) / (OW * 0.36)) ** 2 + ((yy - OH / 2) / (OH * 0.40)) ** 2)
    return np.clip(1.6 - 0.9 * d, 0, 1).astype(np.float32)


def sfoca_bordi(frame, m, forza):
    if forza <= 0.02:
        return frame
    piccolo = cv2.GaussianBlur(cv2.resize(frame, (OW // 4, OH // 4), interpolation=cv2.INTER_AREA), (0, 0), 2.2)
    sfocato = cv2.resize(piccolo, (OW, OH), interpolation=cv2.INTER_LINEAR)
    w1 = (1 - (1 - m) * forza).astype(np.float32)
    return cv2.blendLinear(frame, sfocato, w1, 1 - w1)


def bagliore(frame):
    piccolo = cv2.resize(frame, (OW // 4, OH // 4), interpolation=cv2.INTER_AREA)
    luci = cv2.GaussianBlur(cv2.subtract(piccolo, (165, 165, 165, 0)), (0, 0), 7)
    return cv2.addWeighted(frame, 1.0, cv2.resize(luci, (OW, OH)), 0.55, 0)


FORZA_FUOCO = {"foto": 1.0, "documento": 1.0, "numero": 0.9, "frase": 0.9, "anno": 0.45, "collegamenti": 0.35, "grafico": 0.4}


def gira(spec, cartella, uscita, crf=21):
    cartella = Path(cartella)
    riprese = sorted(spec["riprese"], key=lambda r: r["da"])
    durata = spec["durata"]
    tavolo = impagina(spec, cartella)
    camera = piano_camera(riprese, durata)
    anni = [int(r["anno"]) for r in riprese if str(r.get("anno", "")).lstrip("-").isdigit()]
    vig = vignetta()
    rumore = grana(7)
    mfuoco = maschera_fuoco()
    prima = None
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}",
                             "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-tune", "film", "-crf", str(crf), "-maxrate", "16M", "-bufsize", "32M",
                             "-pix_fmt", "yuv420p", str(uscita)], stdin=subprocess.PIPE)
    anno_attuale = anni[0] if anni else 0
    regione, rx0, ry0, rx1, ry1 = None, 0, 0, 0, 0
    n = int(round(durata * FPS))
    for i in range(n):
        t = i / FPS
        cx, cy, z = camera(t)
        hx, hy = mano_libera(t)
        cx, cy = cx - hx / z, cy - hy / z
        M = np.float32([[z, 0, OW / 2 - cx * z], [0, z, OH / 2 - cy * z]])
        mx, my = OW / 2 / z, OH / 2 / z
        if regione is None or not (rx0 <= cx - mx and cx + mx <= rx1 and ry0 <= cy - my and cy + my <= ry1):
            rx0, ry0, rx1, ry1 = cx - mx * 1.6, cy - my * 1.6, cx + mx * 1.6, cy + my * 1.6
            rx0, ry0 = math.floor(rx0), math.floor(ry0)
            regione = tavolo.regione(rx0, ry0, math.ceil(rx1), math.ceil(ry1))
        Mr = np.float32([[z, 0, OW / 2 - (cx - rx0) * z], [0, z, OH / 2 - (cy - ry0) * z]])
        frame = cv2.warpAffine(regione, Mr, (OW, OH), flags=cv2.INTER_LINEAR, borderValue=rgb2bgr(SFONDO))
        # motion blur: nei movimenti veloci mescolo con la posizione di mezzo fotogramma prima
        if prima is not None:
            velocita = math.hypot((cx - prima[0]) * z, (cy - prima[1]) * z) + abs(z - prima[2]) / z * OW
            if velocita > 14:
                bx, by, bz = (cx + prima[0]) / 2, (cy + prima[1]) / 2, (z + prima[2]) / 2
                if rx0 <= bx - OW / 2 / bz and bx + OW / 2 / bz <= rx1 and ry0 <= by - OH / 2 / bz and by + OH / 2 / bz <= ry1:
                    Mb = np.float32([[bz, 0, OW / 2 - (bx - rx0) * bz], [0, bz, OH / 2 - (by - ry0) * bz]])
                    meta = cv2.warpAffine(regione, Mb, (OW, OH), flags=cv2.INTER_LINEAR, borderValue=rgb2bgr(SFONDO))
                    frame = cv2.addWeighted(frame, 0.5, meta, 0.5, 0)
        prima = (cx, cy, z)
        sc = lambda x, y: (x * z + M[0, 2], y * z + M[1, 2])       # noqa: E731  tavolo -> schermo
        r = next((x for x in riprese if x["da"] <= t < x["a"]), riprese[-1])
        u = t - r["da"]
        tipo = r["tipo"]
        frame = sfoca_bordi(frame, mfuoco, FORZA_FUOCO.get(tipo, 0.6) * camera.fuoco(t))
        prec = riprese[riprese.index(r) - 1] if riprese.index(r) > 0 else None
        if prec is not None and prec["tipo"] == "numero" and u < 1.2:
            # durante il passaggio il numero gia' contato resta sul tavolo
            v = float(prec.get("valore", 0))
            testo_p = f"{prec.get('prefisso', '')}{numero_it(v, prec.get('valore'))}{prec.get('suffisso', '')}"
            sx, sy = sc(*prec["_centro"])
            pp = testo_png(testo_p, F_TITOLO, max(20, int(220 * z / (OW / 2100) * dim_numero(prec, z))), BIANCO)
            sovrapponi(frame, pp, sx - pp.shape[1] / 2, sy - pp.shape[0] / 2 - 40)
        if tipo in ("anno", "collegamenti"):
            pts = [sc(*p) for _, p in r["_punti"]]
            if r.get("_anno_png") is not None and r.get("anno"):
                e = ease((u - 0.15) / 0.7)
                a_png = r["_anno_png"]
                sovrapponi(frame, a_png, OW / 2 - a_png.shape[1] / 2, OH * 0.16 + 30 * (1 - e), e)
            for k, (c, _) in enumerate(r["_punti"]):
                if c.get("evidenzia", True) or tipo == "collegamenti":
                    px, py = pts[k]
                    imp = (u * 1.4 + k * 0.3) % 1
                    cv2.circle(frame, (int(px), int(py)), int(10 + 46 * imp), rgb2bgr(ROSSO), 2, cv2.LINE_AA)
                    cv2.circle(frame, (int(px), int(py)), 9, rgb2bgr(ROSSO), -1, cv2.LINE_AA)
            if tipo == "collegamenti":
                for k in range(1, len(pts)):
                    e = ease((u - 0.4 - (k - 1) * 0.6) / 0.9)
                    if e <= 0:
                        continue
                    (ax, ay), (bx, by) = pts[k - 1], pts[k]
                    lung = math.hypot(bx - ax, by - ay) * e
                    passi = int(lung / 22)
                    for s in range(passi):
                        f0, f1 = s * 22 / max(1, math.hypot(bx - ax, by - ay)), (s * 22 + 12) / max(1, math.hypot(bx - ax, by - ay))
                        cv2.line(frame, (int(ax + (bx - ax) * f0), int(ay + (by - ay) * f0)),
                                 (int(ax + (bx - ax) * f1), int(ay + (by - ay) * f1)), rgb2bgr(ROSSO), 3, cv2.LINE_AA)
        elif tipo == "documento" and "_cerchio" in r:
            fx, fy, rx, ry, ang = r["_cerchio"]
            ev = r.get("evento")
            e = ease((u - (ev - 0.25 if ev is not None else 0.7)) / 0.8)
            if e > 0:
                (sx, sy) = sc(fx, fy)
                cv2.ellipse(frame, (int(sx), int(sy)), (int(rx * z * 1.05), int(ry * z * 1.25)), ang, -100, -100 + 370 * e,
                            rgb2bgr(ROSSO), max(2, int(6 * z)), cv2.LINE_AA)
        elif tipo == "foto":
            for k, (patch, (px, py), didascalia) in enumerate(r.get("_etichette", [])):
                ev = r.get("evento")
                e = ease((u - ((ev - 0.2) if ev is not None and k == 0 else 0.6 + k * 0.7)) / 0.4)
                if e <= 0:
                    continue
                sx, sy = sc(px, py)
                if didascalia:
                    sovrapponi(frame, patch, sx, sy - patch.shape[0], e)
                    continue
                lx, ly = sx + 60, sy - 110
                cv2.circle(frame, (int(sx), int(sy)), 7, rgb2bgr(BIANCO), -1, cv2.LINE_AA)
                cv2.line(frame, (int(sx), int(sy)), (int(sx + (lx - sx) * e), int(sy + (ly + 28 - sy) * e)), rgb2bgr(BIANCO), 2, cv2.LINE_AA)
                sovrapponi(frame, patch, lx, ly, e)
        elif tipo == "numero":
            ev = r.get("evento")
            durata_conta = max(0.6, ev - 0.3) if ev is not None and ev > 0.9 else max(0.5, (r["a"] - r["da"]) * 0.55)
            e = ease((u - 0.3) / durata_conta)   # il numero arriva al valore quando la voce lo dice
            v = float(r.get("valore", 0)) * e
            testo = f"{r.get('prefisso', '')}{numero_it(v, r.get('valore'))}{r.get('suffisso', '')}"
            sx, sy = sc(*r["_centro"])
            p = testo_png(testo, F_TITOLO, int(220 * z / (OW / 2100) * dim_numero(r, z)), BIANCO)
            sovrapponi(frame, p, sx - p.shape[1] / 2, sy - p.shape[0] / 2 - 40)
            lab = testo_png((r.get("etichetta") or "").upper(), F_MONO, 56, ROSSO, ombra=False)
            sovrapponi(frame, lab, sx - lab.shape[1] / 2, sy + p.shape[0] / 2 - 30, min(1, e * 2))
        elif tipo == "grafico" and r.get("_linea"):
            e = ease((u - 0.3) / max(0.6, (r["a"] - r["da"]) * 0.6))
            punti = [sc(*p) for p in r["_linea"]]
            m = max(2, int(len(punti) * e))
            cv2.polylines(frame, [np.int32(punti[:m]).reshape(-1, 1, 2)], False, rgb2bgr(BIANCO), 3, cv2.LINE_AA)
            cv2.circle(frame, tuple(np.int32(punti[m - 1])), 10, rgb2bgr(ROSSO), -1, cv2.LINE_AA)
        # linea del tempo
        if anni:
            obiettivo = int(r["anno"]) if str(r.get("anno", "")).lstrip("-").isdigit() else anno_attuale
            anno_attuale += (obiettivo - anno_attuale) * 0.08
            pass  # niente barra del tempo: decorazione che si sovrapponeva alle etichette (meno e' meglio)
        # pellicola: bagliore + grana + vignetta
        frame = bagliore(frame)
        g = cv2.resize(rumore[i % 6], (OW, OH), interpolation=cv2.INTER_NEAREST)
        frame = np.clip(frame.astype(np.float32) * vig + g[:, :, None], 0, 255).astype(np.uint8)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    proc.wait()
    import shutil
    shutil.rmtree(Path(cartella) / "_tavolo", ignore_errors=True)
    if proc.returncode:
        raise RuntimeError("ffmpeg non ha chiuso il video del motore motion")
