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
def segmento_immagine(img, secondi, uscita, zoom_in=True):
    """Foto o grafica con movimento lento (Ken Burns), riempie 16:9 senza bande nere."""
    frame = max(1, round(secondi * FPS))
    z = f"min(1+0.10*on/{frame},1.10)" if zoom_in else f"max(1.10-0.10*on/{frame},1.0)"
    ff("-loop", "1", "-i", str(img), "-t", f"{secondi:.3f}",
       "-vf", f"scale={L * 2}:{A * 2}:force_original_aspect_ratio=increase,crop={L * 2}:{A * 2},"
              f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frame}:s={L}x{A}:fps={FPS},format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", str(uscita))


def segmento_video(clip, secondi, uscita):
    """Filmato: riempie 16:9, se e' piu' corto del necessario riparte (in loop)."""
    ff("-stream_loop", "-1", "-i", str(clip), "-t", f"{secondi:.3f}",
       "-vf", f"scale={L}:{A}:force_original_aspect_ratio=increase,crop={L}:{A},fps={FPS},format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", str(uscita))


def srt_tempo(t):
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s % 1) * 1000)) % 1000:03d}"


def sottotitoli(tempi, velocita, destinazione):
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
            f.write(f"{i}\n{srt_tempo(r[0]['da'] / velocita)} --> {srt_tempo(r[-1]['a'] / velocita + 0.15)}\n"
                    f"{' '.join(x['parola'] for x in r)}\n\n")
    return len(righe)


def provino(video, d, destinazione, n=6):
    """6 fotogrammi presi a intervalli regolari, in una griglia 3x2."""
    foglio = Image.new("RGB", (640 * 3, 360 * 2))
    for k in range(n):
        tmp = destinazione.with_name(f"_f{k}.jpg")
        ff("-ss", f"{d * (k + 0.5) / n:.2f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=640:360", str(tmp))
        foglio.paste(Image.open(tmp), (640 * (k % 3), 360 * (k // 3)))
        tmp.unlink()
    foglio.save(destinazione, quality=85)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--velocita", type=float, default=float(os.environ.get("VELOCITA_VOCE", "1.12")),
                   help="accelera la voce senza cambiare il tono (Gemini legge lento)")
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
    lavoro = base / "video" / "_pezzi"
    shutil.rmtree(lavoro, ignore_errors=True)
    lavoro.mkdir(parents=True)
    print(f"Montatore · {a.video} · voce {tempi['durata_totale']:.0f}s, velocita' {a.velocita}")

    segmenti = tempi_riprese(regia, tempi, a.velocita)
    # file disponibili per scena (per coprire le riprese senza materiale)
    per_scena = {}
    for s in segmenti:
        m = materiale.get(s["ripresa"]["id"], {})
        if m.get("file") and (base / "archivio" / m["file"]).exists():
            per_scena.setdefault(s["scena"], []).append(m)

    pezzi, montaggio, usati_riserva = [], [], {}
    for i, s in enumerate(segmenti):
        r = s["ripresa"]
        secondi = max(0.5, s["a"] - s["da"])
        m = materiale.get(r["id"], {})
        uscita = lavoro / f"{i:03d}.mp4"
        file = base / "archivio" / m["file"] if m.get("file") else None
        tipo = "grafica"
        if file and file.exists():
            tipo = m.get("tipo", "foto")
        elif r["fonte"] != "grafica":
            # niente materiale: si riusa un altro file della stessa scena (con movimento diverso) o una grafica
            tutti = [x for sc in per_scena.values() for x in sc]
            riserva = ([x for x in per_scena.get(s["scena"], []) if usati_riserva.get(x["id"], 0) < 1]
                       or [x for x in tutti if usati_riserva.get(x["id"], 0) < 1])
            if riserva:
                m = riserva[0]
                usati_riserva[m["id"]] = usati_riserva.get(m["id"], 0) + 1
                file, tipo = base / "archivio" / m["file"], m.get("tipo", "foto")
        if tipo == "video":
            segmento_video(file, secondi, uscita)
        elif tipo == "foto":
            segmento_immagine(file, secondi, uscita, zoom_in=i % 2 == 0)
        else:
            spec = r.get("grafica") or {"tipo": "titolo", "testo": regia.get("titolo") or a.video.replace("_", " ").upper()}
            png = lavoro / f"{i:03d}.jpg"
            disegna_grafica(spec, png)
            segmento_immagine(png, secondi, uscita, zoom_in=True)
        pezzi.append(uscita)
        montaggio.append({"ripresa": r["id"], "scena": s["scena"], "da": s["da"], "a": s["a"], "tipo": tipo,
                          "file": m.get("file") if tipo != "grafica" else None})
        print(f"  {s['da']:7.1f}s  {tipo:7s}  {r['id']}  {(r.get('cerca') or (r.get('grafica') or {}).get('testo') or '')[:40]}")

    elenco = lavoro / "elenco.txt"
    elenco.write_text("".join(f"file '{x.resolve()}'\n" for x in pezzi))
    muto = lavoro / "muto.mp4"
    ff("-f", "concat", "-safe", "0", "-i", str(elenco), "-c", "copy", str(muto))
    voce = lavoro / "voce.m4a"
    ff("-i", str(base / "voce" / "voce_completa.mp3"), "-af", f"atempo={a.velocita},loudnorm=I=-14:TP=-1.5:LRA=11",
       "-c:a", "aac", "-b:a", "192k", str(voce))
    finale = base / "video" / "video.mp4"
    ff("-i", str(muto), "-i", str(voce), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "copy",
       "-shortest", "-movflags", "+faststart", str(finale))

    n = sottotitoli(tempi, a.velocita, base / "video" / "sottotitoli.srt")
    shutil.copy(base / "archivio" / "crediti.txt", base / "video" / "crediti.txt")
    (base / "video" / "montaggio.json").write_text(json.dumps(
        {"video": a.video, "impronta": impronta, "velocita_voce": a.velocita, "durata": durata(finale), "segmenti": montaggio},
        ensure_ascii=False, indent=1))
    # provino: 6 fotogrammi per controllare a colpo d'occhio
    d = durata(finale)
    try:
        provino(finale, d, base / "video" / "provino.jpg")
    except Exception as e:
        print(f"  provino non creato ({e}); il video e' comunque pronto")
    shutil.rmtree(lavoro)
    conta = {t: sum(x["tipo"] == t for x in montaggio) for t in ("video", "foto", "grafica")}
    mm, ss = divmod(int(d), 60)
    Path(os.environ.get("GITHUB_OUTPUT", os.devnull)).open("a").write("montato=si\n")
    print(f"Fatto: video.mp4 ({mm}:{ss:02d}, {finale.stat().st_size / 1e6:.0f} MB), {conta}, {n} sottotitoli")


if __name__ == "__main__":
    main()
