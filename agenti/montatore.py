"""YtB.Vid. -AI — Montatore.

Mette insieme voce, filmati, foto e grafiche e produce il video lungo 16:9.
Ingressi (tutti in output/<video>/):
  regia.json, archivio/materiale.json, archivio/<file>, voce/voce_completa.mp3, voce/tempi.json, copione.json
Uscite (output/<video>/video/):
  video.mp4          1920x1080, 30 fps, H.264 + AAC
  sottotitoli.srt    da caricare su YouTube
  montaggio.json     cosa si vede e quando (serve agli Shorts e al Controllo finale)
  crediti.txt        autori e licenze da mettere in descrizione

Uso:
  python agenti/montatore.py --video venezia_4min [--velocita 1.12]
"""
import annota  # noqa: F401  (motivo degli stop visibile nell'app)
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

L, A, FPS = 1920, 1080, 30
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SFONDO = (9, 12, 22)
COLORI = {"numero": (255, 181, 71), "schema": (59, 164, 255), "mappa": (61, 220, 151), "confronto": (255, 92, 122),
          "titolo": (255, 255, 255), "linea_tempo": (181, 124, 255)}


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def durata(percorso):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(percorso)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def pulisci(t):
    return re.sub(r"[^\w\s']", "", t.lower()).split()


# ---------- tempi: a che secondo parte ogni ripresa ----------
def tempi_riprese(regia, tempi, velocita):
    scene_tempi = {s["id"]: s for s in tempi["scene"]}
    segmenti = []
    for scena in regia["scene"]:
        st = scene_tempi.get(scena["id"])
        if not st:
            continue
        parole = [(pulisci(p["parola"])[0] if pulisci(p["parola"]) else "", p["da"]) for p in st["parole"]]
        riprese = scena["riprese"]
        inizi = []
        cursore = 0
        for i, r in enumerate(riprese):
            cerca = pulisci(r.get("da_frase") or "")[:4]
            trovato = None
            if cerca:
                for j in range(cursore, len(parole) - len(cerca) + 1):
                    if [w for w, _ in parole[j:j + len(cerca)]] == cerca:
                        trovato = j
                        break
            if i == 0:
                inizi.append(st["da"])
            elif trovato is not None:
                inizi.append(parole[trovato][1])
                cursore = trovato + 1
            else:
                inizi.append(None)
        # le riprese senza aggancio si distribuiscono in modo uniforme tra quelle agganciate
        fine_scena = st["a"]
        k = 0
        while k < len(inizi):
            if inizi[k] is None:
                j = k
                while j < len(inizi) and inizi[j] is None:
                    j += 1
                a = inizi[k - 1]
                b = inizi[j] if j < len(inizi) else fine_scena
                passo = (b - a) / (j - k + 1)
                for n in range(k, j):
                    inizi[n] = a + passo * (n - k + 1)
                k = j
            k += 1
        # niente inizi all'indietro
        for n in range(1, len(inizi)):
            inizi[n] = max(inizi[n], inizi[n - 1] + 1.5)
        for n, r in enumerate(riprese):
            da = inizi[n]
            a = inizi[n + 1] if n + 1 < len(riprese) else None
            segmenti.append({"ripresa": r, "scena": scena["id"], "da": da, "a": a})
    # la fine di ogni ultima ripresa di scena e' l'inizio della scena successiva (copre anche la pausa)
    for i, s in enumerate(segmenti):
        if s["a"] is None:
            s["a"] = segmenti[i + 1]["da"] if i + 1 < len(segmenti) else tempi["durata_totale"]
    for s in segmenti:
        s["da"] = round(s["da"] / velocita, 3)
        s["a"] = round(s["a"] / velocita, 3)
    return segmenti


# ---------- grafiche ----------
def disegna_grafica(spec, destinazione):
    tipo = (spec or {}).get("tipo", "titolo")
    testo = ((spec or {}).get("testo") or "").strip() or " "
    colore = COLORI.get(tipo, (255, 255, 255))
    img = Image.new("RGB", (L, A), SFONDO)
    d = ImageDraw.Draw(img)
    # alone colorato e griglia tecnica leggera: stile "sala di controllo"
    alone = Image.new("RGB", (L, A), (0, 0, 0))
    ImageDraw.Draw(alone).ellipse([L * 0.2, A * 0.1, L * 0.8, A * 0.9], fill=tuple(int(c * 0.35) for c in colore))
    img = Image.blend(img, alone.filter(ImageFilter.GaussianBlur(220)), 0.6)
    d = ImageDraw.Draw(img)
    for x in range(0, L, 80):
        d.line([(x, 0), (x, A)], fill=(22, 28, 44), width=1)
    for y in range(0, A, 80):
        d.line([(0, y), (L, y)], fill=(22, 28, 44), width=1)
    # composizione: etichetta piccola sopra, NUMERO enorme colorato, spiegazione sotto; elenchi impilati
    righe = [x.strip() for x in re.split(r"\s*\|\s*|\n", testo) if x.strip()]
    blocchi = []
    if len(righe) > 1:  # elenco / linea del tempo / confronto
        dim = 70 if len(righe) <= 3 else 56
        while dim > 40 and max(d.textbbox((0, 0), "• " + r, font=ImageFont.truetype(FONT_BOLD, dim))[2] for r in righe[:5]) > L * 0.76:
            dim -= 4
        f = ImageFont.truetype(FONT_BOLD, dim)
        for riga in righe[:5]:
            num = re.match(r"^([\d.,]+\s*\w{0,6}:?)\s*(.*)$", riga)
            pezzi = textwrap.wrap(riga, width=max(16, int(L * 0.76 / (dim * 0.62))))
            for k, pz in enumerate(pezzi):
                blocchi.append((("• " if k == 0 else "   ") + pz, f, colore if num else (240, 244, 255)))
    else:
        t = righe[0] if righe else " "
        etichetta, corpo = (t.split(":", 1) + [""])[:2] if ":" in t else ("", t)
        numero = re.search(r"[+\-<>~≈]?\s?\d[\d.,]*\s?(%|cm|km|m\b|metri|anni|mila|milioni|\+)?", corpo)
        if numero and len(numero.group(0).strip()) >= 2:
            grande = numero.group(0).strip()
            resto = (corpo[:numero.start()] + corpo[numero.end():]).strip(" :-,")
        else:
            grande, resto = "", corpo.strip()
        if etichetta.strip():
            blocchi.append((etichetta.strip(), ImageFont.truetype(FONT_BOLD, 60), (170, 180, 205)))
        if grande:
            blocchi.append((grande, ImageFont.truetype(FONT_BOLD, 250 if len(grande) <= 7 else 190), colore))
        if resto:
            dim = 92 if not grande and len(resto) < 28 else 72 if len(resto) < 40 else 58
            for riga in textwrap.wrap(resto, width=max(14, int(1550 / (dim * 0.62)))):
                blocchi.append((riga, ImageFont.truetype(FONT_BOLD, dim), (240, 244, 255) if grande else colore))
    altezze = [d.textbbox((0, 0), t, font=f)[3] - d.textbbox((0, 0), t, font=f)[1] for t, f, _ in blocchi]
    y = (A - sum(altezze) - 36 * (len(blocchi) - 1)) / 2
    for (t, f, c), h in zip(blocchi, altezze):
        w = d.textbbox((0, 0), t, font=f)[2]
        x = (L - w) / 2 if not t.startswith(("• ", "   ")) else L * 0.12
        d.text((x + 4, y - d.textbbox((0, 0), t, font=f)[1] + 4), t, font=f, fill=(0, 0, 0))  # ombra
        d.text((x, y - d.textbbox((0, 0), t, font=f)[1]), t, font=f, fill=c)
        y += h + 36
    d.rectangle([L / 2 - 90, A - 150, L / 2 + 90, A - 142], fill=colore)
    img.save(destinazione, quality=92)


# ---------- segmenti video ----------
def segmento_immagine(img, secondi, uscita, zoom_in=True, sovrimpressione=None, entrata=False):
    """Foto o grafica con movimento lento (Ken Burns), riempie 16:9 senza bande nere."""
    frame = max(1, round(secondi * FPS))
    z = f"min(1+0.08*on/{frame},1.08)" if zoom_in else f"max(1.08-0.08*on/{frame},1.0)"
    filtro = (f"scale={L * 2}:{A * 2}:force_original_aspect_ratio=increase,crop={L * 2}:{A * 2},"
              f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frame}:s={L}x{A}:fps={FPS}"
              + (",fade=in:st=0:d=0.35" if entrata else "") + ",format=yuv420p")
    ingressi = ["-loop", "1", "-i", str(img)]
    if sovrimpressione:
        ingressi += ["-loop", "1", "-i", str(sovrimpressione)]
        filtro = f"[0:v]{filtro}[b];[1:v]format=rgba,fade=in:st=0.3:d=0.5:alpha=1,fade=out:st=2.8:d=0.5:alpha=1[t];[b][t]overlay=0:0:shortest=1,format=yuv420p"
    ff(*ingressi, "-t", f"{secondi:.3f}", "-filter_complex" if sovrimpressione else "-vf", filtro,
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(uscita))


def segmento_conteggio(spec, secondi, uscita, cartella):
    """Grafica numerica: il numero conta da zero al valore in 1,2 secondi, poi resta con uno zoom lento."""
    testo = (spec or {}).get("testo", "")
    inizio = testo.index(":") + 1 if ":" in testo else 0  # si conta il numero principale, non quello nell'etichetta
    corpo = testo[inizio:]
    if re.search(r"\d\s*[-–]\s*\d", corpo) or "\n" in testo or "|" in testo:
        return False  # intervalli ed elenchi restano statici
    m = re.search(r"\d[\d.,]*", corpo)
    if not m or re.fullmatch(r"1[0-9]{3}|20[0-9]{2}", m.group(0)):
        return False  # gli anni non si "contano"
    m_start, m_end = inizio + m.start(), inizio + m.end()
    cifre = m.group(0)
    valore = float(cifre.replace(".", "").replace(",", ".")) if re.fullmatch(r"\d{1,3}(\.\d{3})+", cifre) else \
        float(cifre.replace(",", ".")) if cifre.replace(",", ".").replace(".", "", 1).isdigit() else None
    if valore is None or valore < 2:
        return False
    decimali = 0 if valore >= 10 or float(valore).is_integer() else 1
    passi = int(FPS * 1.2)
    cartella.mkdir(exist_ok=True)
    for k in range(passi + 1):
        t = 1 - (1 - k / passi) ** 3  # rallenta alla fine, come i contatori dei canali grandi
        v = valore * t
        mostra = f"{v:,.{decimali}f}".replace(",", "X").replace(".", ",").replace("X", ".")
        disegna_grafica({**spec, "testo": testo[:m_start] + mostra + testo[m_end:]}, cartella / f"{k:03d}.jpg")
    resto = max(0.1, secondi - (passi + 1) / FPS)
    ff("-framerate", str(FPS), "-i", str(cartella / "%03d.jpg"), "-vf",
       f"tpad=stop_mode=clone:stop_duration={resto:.2f},scale={L}:{A},format=yuv420p", "-t", f"{secondi:.3f}",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(uscita))
    shutil.rmtree(cartella)
    return True


def titolo_capitolo(testo, numero, destinazione):
    """Sovrimpressione in basso a sinistra: numero del capitolo + titolo, stile documentario."""
    img = Image.new("RGBA", (L, A), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f1, f2 = ImageFont.truetype(FONT_BOLD, 34), ImageFont.truetype(FONT_BOLD, 64)
    d.rectangle([110, A - 250, 118, A - 120], fill=(255, 181, 71, 255))
    d.text((140, A - 250), f"CAPITOLO {numero}", font=f1, fill=(255, 181, 71, 255))
    d.text((143, A - 200), testo.upper(), font=f2, fill=(0, 0, 0, 160))
    d.text((140, A - 203), testo.upper(), font=f2, fill=(255, 255, 255, 255))
    img.save(destinazione)


def segmento_video(clip, secondi, uscita, sovrimpressione=None):
    """Filmato a tutto schermo. Mai in loop: se e' corto lo rallenta (max 1.35x) e poi tiene l'ultimo fotogramma."""
    d = durata(clip)
    lento = min(1.35, max(1.0, secondi / max(d, 0.1)))
    resto = max(0.0, secondi - d * lento)
    filtro = (f"setpts={lento:.3f}*PTS,scale={L}:{A}:force_original_aspect_ratio=increase,crop={L}:{A},fps={FPS}"
              + (f",tpad=stop_mode=clone:stop_duration={resto + 0.1:.2f}" if resto > 0 else "") + ",format=yuv420p")
    ingressi = ["-i", str(clip)]
    if sovrimpressione:
        ingressi += ["-loop", "1", "-i", str(sovrimpressione)]
        filtro = f"[0:v]{filtro}[b];[1:v]format=rgba,fade=in:st=0.3:d=0.5:alpha=1,fade=out:st=2.8:d=0.5:alpha=1[t];[b][t]overlay=0:0:shortest=1,format=yuv420p"
    ff(*ingressi, "-t", f"{secondi:.3f}", "-filter_complex" if sovrimpressione else "-vf", filtro,
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(uscita))
    return lento, resto


def srt_tempo(t):
    ms = int(round(max(0.0, t) * 1000))  # in millesimi interi: 4,9996 s diventa 00:00:05,000 e non 00:00:04,000
    h, r = divmod(ms, 3600000)
    m, r = divmod(r, 60000)
    s, ms = divmod(r, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def sottotitoli(tempi, velocita, destinazione, ritardo=0.0):
    """Righe brevi (max ~42 caratteri), spezzate anche alla punteggiatura."""
    righe, attuale = [], []
    for s in tempi["scene"]:
        for p in s["parole"]:
            attuale.append(p)
            testo = " ".join(x["parola"] for x in attuale)
            if len(testo) > 38 or p["parola"][-1:] in ".?!":
                righe.append(attuale)
                attuale = []
        if attuale:
            righe.append(attuale)
            attuale = []
    with open(destinazione, "w", encoding="utf-8") as f:
        for i, r in enumerate(righe, 1):
            fine = r[-1]['a'] / velocita + 0.15
            if i < len(righe):
                fine = min(fine, righe[i][0]['da'] / velocita)  # mai due righe sullo schermo insieme
            f.write(f"{i}\n{srt_tempo(r[0]['da'] / velocita + ritardo)} --> {srt_tempo(fine + ritardo)}\n"
                    f"{' '.join(x['parola'] for x in r)}\n\n")
    return len(righe)


MUSICA = Path("musica")  # musica/<umore>/*.mp3  (mistero, tensione, meraviglia, epico, calmo)


def effetto(nome, cartella):
    """Effetti sonori sintetizzati: whoosh per i capitoli, tic leggero per le grafiche."""
    f = cartella / f"sfx_{nome}.wav"
    if not f.exists():
        if nome == "whoosh":
            ff("-f", "lavfi", "-i", "anoisesrc=color=pink:duration=1.1:amplitude=0.6", "-af",
               "highpass=f=300,lowpass=f=4500,afade=t=in:d=0.55:curve=exp,afade=t=out:st=0.6:d=0.5,volume=0.55", str(f))
        else:
            ff("-f", "lavfi", "-i", "sine=frequency=1800:duration=0.07", "-af", "afade=t=out:d=0.07,volume=0.18", str(f))
    return f


def mixa_audio(voce, totale, segmenti, info_scene, sfx, cartella):
    """Voce in primo piano, musica per umore di scena che si abbassa quando si parla, effetti sonori, mastering."""
    ingressi, filtri, etichette = ["-i", str(voce)], [], ["[v]"]
    filtri.append("[0:a]aformat=channel_layouts=stereo:sample_rates=48000,highpass=f=70,acompressor=threshold=-20dB:ratio=3:attack=5:release=120,asplit=2[v][vsc]")
    n = 1
    # musica: un brano per scena secondo l'umore scelto dal Regista
    pezzi_musica = []
    inizio_scene = {}
    for sgm in segmenti:
        inizio_scene.setdefault(sgm["scena"], sgm["da"])
    scene = list(inizio_scene.items())
    for k, (sid, da) in enumerate(scene):
        a = scene[k + 1][1] if k + 1 < len(scene) else totale
        umore = info_scene.get(sid, {}).get("musica", "meraviglia")
        brani = sorted((MUSICA / umore).glob("*.mp3")) or sorted(MUSICA.glob("*/*.mp3"))
        if brani:
            pezzi_musica.append((brani[k % len(brani)], da, a - da))
    if pezzi_musica:
        parti = []
        for brano, da, dur in pezzi_musica:
            ingressi += ["-stream_loop", "-1", "-i", str(brano)]  # se il brano e' piu' corto della scena riparte
            filtri.append(f"[{n}:a]atrim=0:{dur + 1.5:.2f},asetpts=PTS-STARTPTS,afade=t=in:d=1.2,"
                          f"afade=t=out:st={max(0, dur - 0.3):.2f}:d=1.8,adelay={int(da * 1000)}|{int(da * 1000)},"
                          f"aformat=channel_layouts=stereo:sample_rates=48000[m{n}]")
            parti.append(f"[m{n}]")
            n += 1
        filtri.append(f"{''.join(parti)}amix=inputs={len(parti)}:normalize=0,volume=0.22[mus]")
        filtri.append("[mus][vsc]sidechaincompress=threshold=0.03:ratio=8:attack=40:release=400[musd]")
        etichette.append("[musd]")
    else:
        filtri.append("[vsc]anullsink")
        print("  musica: nessun brano nella cartella musica/ (il video esce con voce ed effetti)")
    for tipo, t in sfx:
        ingressi += ["-i", str(effetto(tipo, cartella))]
        ritardo = max(0, int((t - (0.45 if tipo == "whoosh" else 0)) * 1000))
        filtri.append(f"[{n}:a]adelay={ritardo}|{ritardo},aformat=channel_layouts=stereo:sample_rates=48000[s{n}]")
        etichette.append(f"[s{n}]")
        n += 1
    filtri.append(f"{''.join(etichette)}amix=inputs={len(etichette)}:normalize=0:duration=first,"
                  "loudnorm=I=-14:TP=-1.5:LRA=11[out]")
    uscita = cartella / "audio.wav"
    ff(*ingressi, "-filter_complex", ";".join(filtri), "-map", "[out]", "-ar", "48000", "-t", f"{totale:.3f}", str(uscita))
    return uscita


def provino(video, d, destinazione, n=6):
    """6 fotogrammi presi a intervalli regolari, in una griglia 3x2."""
    foglio = Image.new("RGB", (640 * 3, 360 * 2))
    for k in range(n):
        tmp = destinazione.with_name(f"_f{k}.jpg")
        ff("-ss", f"{d * (k + 0.5) / n:.2f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=640:360", str(tmp))
        foglio.paste(Image.open(tmp), (640 * (k % 3), 360 * (k // 3)))
        tmp.unlink()
    foglio.save(destinazione, quality=85)


def frase_della_voce(r, scena_id, testi_scene, titolo=""):
    """La frase che la voce dice all'inizio della ripresa (per le grafiche di riserva)."""
    frase = r.get("da_frase") or ""
    testo = testi_scene.get(scena_id, "")
    k = testo.lower().find(frase.lower()) if frase else -1
    pezzo = testo[k:] if k >= 0 else frase
    frase_intera = re.split(r"(?<=[.!?])\s", pezzo)[0]
    return " ".join(frase_intera.split()[:9]).strip(" ,;:") or titolo


def riserva(regia):
    """Quando manca la foto: la camera torna sulla mappa del luogo (nessun testo che ripete la voce)."""
    lg = regia.get("luogo") or {}
    if isinstance(lg.get("lon"), (int, float)) and isinstance(lg.get("lat"), (int, float)):
        return {"tipo": "anno", "citta": [{"nome": lg.get("nome", ""), "lon": lg["lon"], "lat": lg["lat"]}]}
    return {"tipo": "frase", "testo": regia.get("titolo", "")[:40]}


VUOTE = set("il lo la i gli le un una uno di da in con su per tra fra e o ma che a al alla del della dei delle nel nella si non è era sono".split())


def quando_detto(testo, da, a, parole, velocita):
    """Secondo (nel video) in cui la voce pronuncia la parola chiave di `testo` dentro la ripresa [da, a]."""
    chiavi = [w for w in pulisci(str(testo)) if w not in VUOTE and len(w) > 2] or pulisci(str(testo))
    for w0 in chiavi[:3]:
        for w, t in parole:
            tv = t / velocita
            if da - 0.2 <= tv < a and (w == w0 or (len(w0) > 4 and w.startswith(w0[:5]))):
                return round(tv - da, 2)
    return None


def tabella_tempi(riprese, testi_voce, dest):
    """Beat table: tempo -> cosa dice la voce -> protagonista sullo schermo -> testo a video."""
    righe = ["| Tempo | Voce | Protagonista sullo schermo | Testo a video |", "|---|---|---|---|"]
    for mo, voce in zip(riprese, testi_voce):
        prot = {"foto": "foto: " + str(mo.get("file", "")), "documento": "documento: " + str(mo.get("titolo", "")),
                "numero": "numero che conta", "anno": "mappa + anno", "collegamenti": "mappa: collegamento tra città",
                "frase": "frase a schermo", "grafico": "grafico"}.get(mo["tipo"], mo["tipo"])
        testo = mo.get("testo") or mo.get("evidenzia") or (f"{mo.get('prefisso', '')}{mo.get('valore', '')}{mo.get('suffisso', '')} {mo.get('etichetta', '')}" if mo["tipo"] == "numero" else "") \
            or " · ".join(e.get("testo", "") for e in mo.get("etichette", []) or []) or str(mo.get("anno", "") or "")
        ev = f" (colpo a {mo['da'] + mo['evento']:.1f}s)" if mo.get("evento") is not None else ""
        righe.append(f"| {int(mo['da'] // 60)}:{mo['da'] % 60:04.1f} | {voce} | {prot}{ev} | {testo.strip()} |")
    dest.write_text("\n".join(righe) + "\n", encoding="utf-8")


def monta_motion(segmenti, materiale, base, lavoro, testi_scene, regia, info_scene, tempi=None, velocita=1.0):
    """Stile documentario "tavolo": un unico movimento di camera sulla mappa con foto, documenti, numeri."""
    from motion import gira
    cartella = lavoro / "img"
    cartella.mkdir(parents=True, exist_ok=True)
    riprese, montaggio, sfx, voci = [], [], [], []
    for i, s in enumerate(segmenti):
        r = s["ripresa"]
        mo = dict(r.get("motion") or {"tipo": "foto"})
        m = materiale.get(r["id"], {})
        file = base / "archivio" / m["file"] if m.get("file") else None
        if mo["tipo"] == "foto":
            if file and file.exists():
                nome = f"{i:03d}.jpg"
                if m.get("tipo") == "video":
                    ff("-ss", "1", "-i", str(file), "-frames:v", "1", "-q:v", "2", str(cartella / nome))
                else:
                    ff("-i", str(file), "-q:v", "2", str(cartella / nome))
                mo["file"] = nome
            elif riprese:
                # nessuna foto: resta sulla ripresa precedente (niente viaggio a vuoto sulla mappa)
                riprese[-1]["a"] = s["a"]
                montaggio[-1]["a"] = s["a"]
                voci[-1] += " " + frase_della_voce(r, s["scena"], testi_scene)
                print(f"  {s['da']:7.1f}s  (senza foto: allungo la ripresa precedente) {r['id']}")
                continue
            else:
                mo = riserva(regia)
        if mo["tipo"] == "numero":
            try:
                zero = float(mo.get("valore") or 0) == 0
            except (TypeError, ValueError):
                zero = True
            if zero:
                mo = {"tipo": "frase", "testo": " ".join(str(mo.get("etichetta") or "").split()[:5]) or regia.get("titolo", "")[:40]}
        if mo["tipo"] == "frase" and len(str(mo.get("testo", "")).split()) > 5:
            mo = riserva(regia)  # niente frasi lunghe che ripetono la voce: torno sulla mappa del luogo
        mo["da"], mo["a"] = s["da"], s["a"]
        # il "colpo" visivo (cerchio, numero che arriva, etichetta) cade sulla parola detta dalla voce
        if tempi:
            parole = [(pulisci(p["parola"])[0] if pulisci(p["parola"]) else "", p["da"]) for sc in tempi["scene"] for p in sc["parole"]]
            chiave = {"documento": mo.get("evidenzia"), "numero": mo.get("etichetta") or mo.get("valore"),
                      "foto": (mo.get("etichette") or [{}])[0].get("testo") if mo.get("etichette") else None,
                      "anno": mo.get("anno")}.get(mo["tipo"])
            if chiave:
                mo["evento"] = quando_detto(chiave, s["da"], s["a"], parole, velocita)
        riprese.append(mo)
        voci.append(frase_della_voce(r, s["scena"], testi_scene))
        if i:
            prima = segmenti[i - 1]["scena"] != s["scena"]
            sfx.append(("whoosh" if prima or mo["tipo"] in ("anno", "collegamenti") else "tic", s["da"]))
        montaggio.append({"ripresa": r["id"], "scena": s["scena"], "da": s["da"], "a": s["a"], "tipo": mo["tipo"],
                          "file": m.get("file") if mo["tipo"] == "foto" else None})
        print(f"  {s['da']:7.1f}s  {mo['tipo']:12s} {r['id']}  {(mo.get('testo') or mo.get('titolo') or mo.get('anno') or r.get('cerca') or '')[:40]}")
    tabella_tempi(riprese, voci, base / "video" / "tabella_tempi.md")
    print("  tabella dei tempi salvata in video/tabella_tempi.md")
    video = lavoro / "gradato.mp4"
    gira({"durata": segmenti[-1]["a"], "luogo": regia.get("luogo"), "riprese": riprese}, cartella, video)
    return video, montaggio, sfx


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--velocita", type=float, default=float(os.environ.get("VELOCITA_VOCE") or 0),
                   help="accelera la voce senza cambiare il tono (0 = automatico: 1.12 per Gemini, 1.0 per ElevenLabs)")
    a = p.parse_args()
    base = Path("output") / a.video
    regia = json.loads((base / "regia.json").read_text())
    mancanti = [f for f in ("voce/voce_completa.mp3", "voce/tempi.json", "archivio/materiale.json") if not (base / f).exists()]
    if mancanti:
        print(f"Aspetto l'altro agente: mancano {', '.join(mancanti)}")
        Path(os.environ.get("GITHUB_OUTPUT", os.devnull)).open("a").write("montato=no\n")
        return
    tempi = json.loads((base / "voce" / "tempi.json").read_text())
    materiale = {m["id"]: m for m in json.loads((base / "archivio" / "materiale.json").read_text())}
    if {m for m in materiale} != {r["id"] for sc in regia["scene"] for r in sc["riprese"]}:
        print("Aspetto l'Archivista: il materiale non corrisponde ancora alla regia attuale")
        Path(os.environ.get("GITHUB_OUTPUT", os.devnull)).open("a").write("montato=no\n")
        return
    # Voce e Archivista chiamano entrambi il Montatore: si monta solo quando ci sono tutti e due,
    # e una volta sola per gli stessi ingressi
    impronta = hashlib.sha1(b"".join((base / f).read_bytes() for f in
                                     ("regia.json", "voce/tempi.json", "archivio/materiale.json"))).hexdigest()[:12]
    gia = base / "video" / "montaggio.json"
    if gia.exists() and json.loads(gia.read_text()).get("impronta") == impronta and not os.environ.get("FORZA"):
        print(f"Video gia' montato con questi ingressi ({impronta}): niente da fare")
        Path(os.environ.get("GITHUB_OUTPUT", os.devnull)).open("a").write("montato=no\n")
        return
    if not a.velocita:
        stimati = any(json.loads(f.read_text()).get("stimati") for f in (base / "voce").glob("0*.json"))
        a.velocita = 1.12 if stimati else 1.0
    lavoro = base / "video" / "_pezzi"
    shutil.rmtree(lavoro, ignore_errors=True)
    lavoro.mkdir(parents=True)
    print(f"Montatore · {a.video} · voce {tempi['durata_totale']:.0f}s, velocita' {a.velocita}")

    segmenti = tempi_riprese(regia, tempi, a.velocita)
    copione = json.loads((base / "copione.json").read_text()) if (base / "copione.json").exists() else {}
    testi_scene = {sc["id"]: sc["testo"] for sc in copione.get("scene", [])}
    info_scene = {sc["id"]: sc for sc in regia["scene"]}
    ordine_scene = [sc["id"] for sc in regia["scene"]]

    if regia.get("stile") == "motion":
        gradato, montaggio, sfx = monta_motion(segmenti, materiale, base, lavoro, testi_scene, regia, info_scene, tempi, a.velocita)
        simili = []
    else:
        gradato, montaggio, sfx, simili = monta_classico(segmenti, materiale, base, lavoro, testi_scene, regia, info_scene, ordine_scene)
    totale = durata(gradato)
    voce = lavoro / "voce.wav"
    ff("-i", str(base / "voce" / "voce_completa.mp3"), "-af", f"atempo={a.velocita}", "-ar", "48000", str(voce))
    audio = mixa_audio(voce, totale, segmenti, info_scene, sfx, lavoro)
    finale = base / "video" / "video.mp4"
    ff("-i", str(gradato), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
       "-shortest", "-movflags", "+faststart", str(finale))
    return fine_montaggio(a, base, tempi, finale, impronta, simili, montaggio, lavoro, regia.get("stile", "classico"))


def monta_classico(segmenti, materiale, base, lavoro, testi_scene, regia, info_scene, ordine_scene):
    pezzi, montaggio, impronte, sfx = [], [], {}, []
    for i, s in enumerate(segmenti):
        r = s["ripresa"]
        secondi = max(0.5, s["a"] - s["da"])
        m = materiale.get(r["id"], {})
        uscita = lavoro / f"{i:03d}.mp4"
        file = base / "archivio" / m["file"] if m.get("file") else None
        tipo = m.get("tipo", "foto") if file and file.exists() else "grafica"
        # titolo del capitolo sulla prima ripresa di ogni scena (tranne il gancio)
        sovra = None
        prima = i == 0 or segmenti[i - 1]["scena"] != s["scena"]
        n_scena = ordine_scene.index(s["scena"]) if s["scena"] in ordine_scene else 0
        if prima and n_scena > 0 and info_scene.get(s["scena"], {}).get("capitolo"):
            sovra = lavoro / f"cap{i:03d}.png"
            titolo_capitolo(info_scene[s["scena"]]["capitolo"], n_scena, sovra)
            sfx.append(("whoosh", s["da"]))
        nota = ""
        if tipo == "video":
            lento, resto = segmento_video(file, secondi, uscita, sovra)
            nota = f"rallentato {lento:.2f}x" + (f", fermo {resto:.1f}s" if resto else "") if lento > 1.01 else ""
        elif tipo == "foto":
            segmento_immagine(file, secondi, uscita, zoom_in=i % 2 == 0, sovrimpressione=sovra)
        else:
            spec = r.get("grafica")
            if not spec:
                # nessuna immagine all'altezza: tipografia animata con la frase della voce, mai un riuso
                spec = {"tipo": "titolo", "testo": frase_della_voce(r, s["scena"], testi_scene, regia.get("titolo", ""))}
            png = lavoro / f"{i:03d}.jpg"
            if not (spec.get("tipo") == "numero" and not sovra and segmento_conteggio(spec, secondi, uscita, lavoro / f"c{i:03d}")):
                disegna_grafica(spec, png)
                segmento_immagine(png, secondi, uscita, zoom_in=True, sovrimpressione=sovra, entrata=True)
            if not prima:
                sfx.append(("tic", s["da"]))
        # controllo ripetizioni: impronta visiva del fotogramma centrale
        try:
            fot = lavoro / "_f.jpg"
            ff("-ss", f"{secondi / 2:.2f}", "-i", str(uscita), "-frames:v", "1", "-vf", "scale=16:9,format=gray", str(fot))
            px = list(Image.open(fot).convert("L").tobytes())
            media = sum(px) / len(px)
            impronte[i] = [p > media for p in px]
        except Exception:
            pass
        pezzi.append(uscita)
        montaggio.append({"ripresa": r["id"], "scena": s["scena"], "da": s["da"], "a": s["a"], "tipo": tipo,
                          "file": m.get("file") if tipo != "grafica" else None})
        print(f"  {s['da']:7.1f}s  {tipo:7s}  {r['id']}  {(r.get('cerca') or (r.get('grafica') or {}).get('testo') or r.get('prompt') or '')[:40]}  {nota}")

    # immagini quasi identiche (escluse le grafiche, che hanno lo stesso stile)
    simili = []
    reali = [k for k in impronte if montaggio[k]["tipo"] != "grafica"]
    for x in range(len(reali)):
        for y in range(x + 1, len(reali)):
            a1, b1 = impronte[reali[x]], impronte[reali[y]]
            if sum(p != q for p, q in zip(a1, b1)) <= 12:
                simili.append((montaggio[reali[x]]["ripresa"], montaggio[reali[y]]["ripresa"]))
    for x, y in simili:
        print(f"  ATTENZIONE: {x} e {y} sembrano quasi uguali")

    elenco = lavoro / "elenco.txt"
    elenco.write_text("".join(f"file '{x.resolve()}'\n" for x in pezzi))
    muto = lavoro / "muto.mp4"
    ff("-f", "concat", "-safe", "0", "-i", str(elenco), "-c", "copy", str(muto))
    # colore da film: contrasto e saturazione leggeri, vignettatura, grana fine
    gradato = lavoro / "gradato.mp4"
    ff("-i", str(muto), "-vf", "eq=contrast=1.06:saturation=1.10:gamma=0.98,vignette=angle=PI/6,noise=alls=3:allf=t,format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", str(gradato))
    return gradato, montaggio, sfx, simili


def aggiungi_sigla(finale, lavoro):
    """Attacca la sigla del canale (assets/intro.mp4 prima, assets/outro.mp4 dopo). Ritorna la durata dell'intro."""
    intro, outro = Path("assets/intro.mp4"), Path("assets/outro.mp4")
    canale = json.loads(Path("config/canale.json").read_text(encoding="utf-8"))
    if not canale.get("sigla", True) or not intro.exists() or not outro.exists():
        return 0.0
    corpo = lavoro / "corpo.mp4"
    shutil.move(str(finale), corpo)
    ff("-i", str(intro), "-i", str(corpo), "-i", str(outro), "-filter_complex",
       "[0:v]fps=30,format=yuv420p,setsar=1[v0];[1:v]fps=30,format=yuv420p,setsar=1[v1];[2:v]fps=30,format=yuv420p,setsar=1[v2];"
       "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[a0];[1:a]aformat=sample_rates=48000:channel_layouts=stereo[a1];"
       "[2:a]aformat=sample_rates=48000:channel_layouts=stereo[a2];[v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[v][a]",
       "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-maxrate", "16M", "-bufsize", "32M",
       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(finale))
    d = durata(intro)
    print(f"  sigla aggiunta: intro {d:.1f}s + outro {durata(outro):.1f}s")
    return d


def fine_montaggio(a, base, tempi, finale, impronta, simili, montaggio, lavoro, stile):
    ritardo = aggiungi_sigla(finale, lavoro)
    n = sottotitoli(tempi, a.velocita, base / "video" / "sottotitoli.srt", ritardo)
    shutil.copy(base / "archivio" / "crediti.txt", base / "video" / "crediti.txt")
    (base / "video" / "montaggio.json").write_text(json.dumps(
        {"video": a.video, "impronta": impronta, "velocita_voce": a.velocita, "stile": stile, "durata": durata(finale), "intro": ritardo,
         "immagini_simili": simili, "segmenti": montaggio},
        ensure_ascii=False, indent=1))
    # provino: 6 fotogrammi per controllare a colpo d'occhio
    d = durata(finale)
    try:
        provino(finale, d, base / "video" / "provino.jpg")
    except Exception as e:
        print(f"  provino non creato ({e}); il video e' comunque pronto")
    shutil.rmtree(lavoro)
    conta = {}
    for x in montaggio:
        conta[x["tipo"]] = conta.get(x["tipo"], 0) + 1
    mm, ss = divmod(int(d), 60)
    Path(os.environ.get("GITHUB_OUTPUT", os.devnull)).open("a").write("montato=si\n")
    print(f"Fatto: video.mp4 ({mm}:{ss:02d}, {finale.stat().st_size / 1e6:.0f} MB), {conta}, {n} sottotitoli")


if __name__ == "__main__":
    main()
