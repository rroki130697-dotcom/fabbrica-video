"""YtB.Vid. -AI — Editor Shorts.

Dal video lungo ricava 3 Shorts verticali 9:16 (almeno 2 sempre), ognuno completo di:
  short_N.mp4       1080x1920, 30-58 secondi, sottotitoli grandi parola per parola, audio masterizzato
  copertina_N.jpg   copertina con il testo a effetto
  info.json         titolo, descrizione, hashtag per ogni Short (+ quale consiglia l'agente)
  shorts.md         tutto in chiaro per scegliere il migliore
Ingressi (output/<video>/): copione.json, regia.json, voce/tempi.json, voce/voce_completa.mp3,
                            video/montaggio.json, archivio/<file>

Uso:
  python agenti/shorts.py --video venezia_4min
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.dirname(__file__))
from comune import chiedi_ai, estrai_json  # noqa: E402
from montatore import disegna_grafica, durata, effetto, ff  # noqa: E402

W, H, FPS = 1080, 1920, 30
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
GIALLO = (255, 200, 40)

ISTRUZIONI = """Sei l'editor Shorts di YtB.Vid. -AI e conosci a memoria cosa fa girare uno Short su YouTube:
il primo secondo deve fermare il pollice, il valore arriva in fretta e la fine invoglia a riguardarlo o a
cercare il video lungo. Scegli momenti AUTONOMI (si capiscono senza il resto del video).
Rispondi solo con JSON valido."""


def controlla_audio(file, attesa, nome):
    """Ferma tutto se l'audio ha buchi: i secondi di suono davvero decodificati devono coprire la durata attesa."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(file), "-map", "0:a", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True, check=True)
    secondi = len(r.stdout) / 2 / 16000
    if abs(secondi - attesa) > 0.25:
        sys.exit(f"ERRORE: {nome} ha l'audio di {secondi:.1f}s invece di {attesa:.1f}s (buchi nella voce)")
    print(f"  {nome}: audio continuo, {secondi:.1f}s su {attesa:.1f}s")


def controlla_video(file, attesa, nome):
    """Ferma tutto se mancano fotogrammi: contati davvero, non letti dall'intestazione."""
    n = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames", "-of", "csv=p=0", str(file)], capture_output=True, text=True).stdout.strip()
    secondi = float(n or 0) / FPS
    if abs(secondi - attesa) > 0.5:
        sys.exit(f"ERRORE: {nome}: le immagini durano {secondi:.1f}s invece di {attesa:.1f}s")
    print(f"  {nome}: immagini complete, {secondi:.1f}s su {attesa:.1f}s")


def pulisci(t):
    return re.sub(r"[^\w']", "", t.lower())


def scegli_momenti(copione, parole_totali):
    testo = "\n\n".join(f"[{s['id']}]\n{s['testo']}" for s in copione["scene"])
    richiesta = f"""Video: {copione.get('titolo_lavoro')}
Copione completo (diviso in scene):
{testo}

Scegli i 3 momenti migliori per 3 Shorts diversi tra loro. Ogni momento:
- e' un pezzo CONTINUO del copione, da 70 a 140 parole (circa 30-58 secondi);
- inizia con una frase che e' gia' un gancio (domanda, numero sorprendente, affermazione forte);
- "inizio" = le prime 6 parole ESATTE del pezzo, "fine" = le ultime 6 parole ESATTE (copiate dal copione).
Per ognuno scrivi anche:
- "titolo": max 55 caratteri, curiosita' forte, senza clickbait falso;
- "testo_copertina": max 4 parole, d'impatto;
- "gancio_schermo": max 5 parole mostrate a schermo nel primo secondo;
- "descrizione": 2 righe che rimandano al video completo;
- "hashtag": 5-7 hashtag in italiano pertinenti (incluso #shorts);
- "voto": 1-10 quanto pensi possa diventare virale, e "perche'".
Formato: {{"shorts":[{{"inizio":"","fine":"","titolo":"","testo_copertina":"","gancio_schermo":"","descrizione":"",
"hashtag":[""],"voto":0,"perche":""}}]}}"""
    risposta, _ = chiedi_ai(ISTRUZIONI, richiesta, max_token=12000)
    return estrai_json(risposta).get("shorts", [])


def trova_intervallo(parole, inizio, fine, velocita):
    """Da frasi del copione a secondi nella voce (gia' accelerata)."""
    seq = [pulisci(p["parola"]) for p in parole]

    def cerca(frase, da=0):
        chiavi = [pulisci(w) for w in frase.split() if pulisci(w)][:6]
        for n in (len(chiavi), 4, 3):
            k = chiavi[:n]
            for j in range(da, len(seq) - len(k) + 1):
                if seq[j:j + len(k)] == k:
                    return j
        return None

    i = cerca(inizio)
    if i is None:
        return None
    chiavi_fine = [pulisci(w) for w in fine.split() if pulisci(w)][-4:]
    j = None
    for x in range(i, len(seq) - len(chiavi_fine) + 1):
        if seq[x:x + len(chiavi_fine)] == chiavi_fine:
            j = x + len(chiavi_fine) - 1
            break
    if j is None:
        return None
    return parole[i]["da"] / velocita, parole[j]["a"] / velocita + 0.25, parole[i:j + 1]


# ---------- immagini verticali ----------
def verticale_video(clip, inizio_clip, secondi, uscita):
    ff("-ss", f"{inizio_clip:.2f}", "-i", str(clip), "-t", f"{secondi:.3f}", "-vf",
       f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},"
       f"tpad=stop_mode=clone:stop_duration={secondi:.2f},format=yuv420p",
       "-t", f"{secondi:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(uscita))


def verticale_foto(img, secondi, uscita, zoom_in=True):
    frame = max(1, round(secondi * FPS))
    z = f"min(1+0.10*on/{frame},1.10)" if zoom_in else f"max(1.10-0.10*on/{frame},1.0)"
    ff("-loop", "1", "-i", str(img), "-t", f"{secondi:.3f}", "-vf",
       f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
       f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frame}:s={W}x{H}:fps={FPS},format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(uscita))


def grafica_verticale(spec, destinazione, cartella):
    """La grafica 16:9 del Montatore al centro, su sfondo sfocato dello stesso colore: leggibile in verticale."""
    tmp = cartella / "_g169.jpg"
    disegna_grafica(spec, tmp)
    g = Image.open(tmp)
    fondo = g.resize((H * 16 // 9, H)).crop(((H * 16 // 9 - W) // 2, 0, (H * 16 // 9 - W) // 2 + W, H))
    fondo = fondo.filter(ImageFilter.GaussianBlur(40))
    davanti = g.resize((W, W * 9 // 16))
    fondo.paste(davanti, (0, (H - davanti.height) // 2))
    fondo.save(destinazione, quality=92)
    tmp.unlink()


# ---------- sottotitoli parola per parola (stile Shorts) ----------
def ass_tempo(t):
    h, r = divmod(max(0, t), 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def sottotitoli_ass(parole, t0, velocita, gancio, destinazione):
    righe = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
             "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             "Style: Sub,DejaVu Sans,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1",
             "Style: Gancio,DejaVu Sans,84,&H0028C8FF,&H0028C8FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,8,3,8,60,60,260,1",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    if gancio:
        righe.append(f"Dialogue: 1,{ass_tempo(0)},{ass_tempo(2.2)},Gancio,,0,0,0,,{{\\fad(120,250)}}{gancio.upper()}")
    gruppo = []
    gruppi = []
    for p in parole:
        gruppo.append(p)
        if len(gruppo) == 3 or p["parola"][-1:] in ".?!,;:":
            gruppi.append(gruppo)
            gruppo = []
    if gruppo:
        gruppi.append(gruppo)
    for n, g in enumerate(gruppi):
        prossimo = gruppi[n + 1][0]["da"] / velocita - t0 if n + 1 < len(gruppi) else None
        for k, p in enumerate(g):
            da = p["da"] / velocita - t0
            a = (g[k + 1]["da"] / velocita - t0) if k + 1 < len(g) else (g[-1]["a"] / velocita - t0 + 0.08)
            if prossimo is not None:
                a = min(a, prossimo)  # mai due righe di sottotitoli insieme (si sovrapporrebbero)
            testo = " ".join(("{\\c&H0028C8FF&}" + x["parola"].upper() + "{\\c&H00FFFFFF&}") if j == k else x["parola"].upper()
                             for j, x in enumerate(g))
            righe.append(f"Dialogue: 0,{ass_tempo(da)},{ass_tempo(a)},Sub,,0,0,0,,{{\\pos({W // 2},{int(H * 0.68)})}}{testo}")
    destinazione.write_text("\n".join(righe) + "\n", encoding="utf-8")


def copertina(fotogramma, testo, destinazione):
    img = Image.open(fotogramma).convert("RGB").resize((W, H))
    ombra = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ombra)
    for y in range(H // 2, H):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(200 * (y - H // 2) / (H // 2))))
    img = Image.alpha_composite(img.convert("RGBA"), ombra).convert("RGB")
    d = ImageDraw.Draw(img)
    parole = testo.upper().split()
    righe = [" ".join(parole[i:i + 2]) for i in range(0, len(parole), 2)]
    dim = 150
    while dim > 70 and max(d.textbbox((0, 0), r, font=ImageFont.truetype(FONT_BOLD, dim), stroke_width=10)[2] for r in righe) > W * 0.88:
        dim -= 6
    f = ImageFont.truetype(FONT_BOLD, dim)
    y = int(H * 0.60)
    for k, r in enumerate(righe):
        w = d.textbbox((0, 0), r, font=f, stroke_width=10)[2]
        d.text(((W - w) / 2, y), r, font=f, fill=GIALLO if k == len(righe) - 1 else (255, 255, 255),
               stroke_width=10, stroke_fill=(0, 0, 0))
        y += int(dim * 1.15)
    img.save(destinazione, quality=92)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    p.add_argument("--quanti", type=int, default=3)
    a = p.parse_args()
    base = Path("output") / a.video
    copione = json.loads((base / "copione.json").read_text())
    regia = json.loads((base / "regia.json").read_text())
    tempi = json.loads((base / "voce" / "tempi.json").read_text())
    montaggio = json.loads((base / "video" / "montaggio.json").read_text())
    velocita = montaggio.get("velocita_voce", 1.0)
    riprese = {r["id"]: r for sc in regia["scene"] for r in sc["riprese"]}
    parole = [p for s in tempi["scene"] for p in s["parole"]]
    uscita = base / "shorts"
    shutil.rmtree(uscita, ignore_errors=True)
    uscita.mkdir(parents=True)
    lavoro = uscita / "_lavoro"
    lavoro.mkdir()
    print(f"Editor Shorts · {a.video}")

    proposte = scegli_momenti(copione, len(parole))
    voce_acc = lavoro / "voce.wav"
    ff("-i", str(base / "voce" / "voce_completa.mp3"), "-af", f"atempo={velocita}", "-ar", "48000", str(voce_acc))
    fine_voce = durata(voce_acc)
    fatti = []
    for n, pr in enumerate(proposte, 1):
        iv = trova_intervallo(parole, pr.get("inizio", ""), pr.get("fine", ""), velocita)
        if not iv:
            print(f"  proposta {n}: frasi non trovate nella voce, scartata")
            continue
        t0, t1, parole_short = iv
        t1 = min(t1, fine_voce - 0.02)  # l'ultimo Short non puo' finire dopo la fine della voce (sarebbe un "buco")
        if not 15 <= t1 - t0 <= 75:
            print(f"  proposta {n}: durata {t1 - t0:.0f}s fuori misura, scartata")
            continue
        k = len(fatti) + 1
        pezzi = []
        if montaggio.get("stile") == "motion":
            # stile "tavolo": lo Short prende il tratto del video lungo, in verticale su fondo sfocato
            muto = lavoro / f"muto{k}.mp4"
            ff("-ss", f"{t0 + montaggio.get('intro', 0):.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(base / "video" / "video.mp4"), "-filter_complex",
               f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40:2,eq=brightness=-0.12[bg];"
               f"[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2-200,setpts=N/{FPS}/TB,fps={FPS},format=yuv420p",
               "-an", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(muto))
            controlla_video(muto, t1 - t0, f"immagini dello Short {k}")
            pezzi = [muto]
        # le stesse riprese del video lungo nello stesso momento, rifatte in verticale a tutto schermo
        nel_tratto = [sg for sg in montaggio["segmenti"] if min(sg["a"], t1) - max(sg["da"], t0) >= 0.2]
        vere = [sg for sg in nel_tratto if sg.get("file") and (base / "archivio" / sg["file"]).exists()]
        nel_tratto.sort(key=lambda x: x["da"])
        inizio_pezzo = t0
        for i, sg in enumerate([] if montaggio.get("stile") == "motion" else nel_tratto):
            # pezzi contigui: ogni pezzo arriva fino all'inizio del successivo, l'ultimo fino alla fine dello Short
            fine_pezzo = t1 if i == len(nel_tratto) - 1 else max(min(nel_tratto[i + 1]["da"], t1), inizio_pezzo + 0.2)
            da, a2 = inizio_pezzo, fine_pezzo
            inizio_pezzo = fine_pezzo
            if not pezzi and not sg.get("file") and vere:
                # il primo secondo ferma il pollice: si apre sempre su un'immagine vera, mai su una scritta
                sg = {**sg, "file": vere[0]["file"], "tipo": vere[0]["tipo"], "sostituito": True}
            sec = a2 - da
            out = lavoro / f"s{k}_{len(pezzi):03d}.mp4"
            r = riprese.get(sg["ripresa"], {})
            f = base / "archivio" / sg["file"] if sg.get("file") else None
            if f and f.exists() and sg["tipo"] == "video":
                # da dove partire nel filmato: mai oltre la sua fine (un filmato sostituito riparte da zero)
                off = 0.0 if sg.get("sostituito") else max(0.0, da - sg["da"])
                lungo = durata(f)
                if off + 0.3 > lungo:
                    off = max(0.0, lungo - sec)
                verticale_video(f, off, sec, out)
            elif f and f.exists():
                verticale_foto(f, sec, out, zoom_in=len(pezzi) % 2 == 0)
            else:
                spec = r.get("grafica") or {"tipo": "titolo", "testo": pr.get("testo_copertina", "")}
                png = lavoro / f"g{k}_{len(pezzi):03d}.jpg"
                grafica_verticale(spec, png, lavoro)
                verticale_foto(png, sec, out)
            pezzi.append(out)
        if not pezzi:
            print(f"  proposta {n}: nessuna ripresa nel tratto {t0:.0f}-{t1:.0f}s, scartata")
            continue
        if montaggio.get("stile") != "motion":
            elenco = lavoro / f"elenco{k}.txt"
            elenco.write_text("".join(f"file '{x.resolve()}'\n" for x in pezzi))
            muto = lavoro / f"muto{k}.mp4"
            # unione rifatta (non copiata): tempi puliti a 30 fotogrammi al secondo, nessun fotogramma perso dopo
            ff("-f", "concat", "-safe", "0", "-i", str(elenco), "-vf", f"setpts=N/{FPS}/TB,fps={FPS},format=yuv420p",
               "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-an", str(muto))
            controlla_video(muto, t1 - t0, f"immagini dello Short {k}")
        ass = lavoro / f"sub{k}.ass"
        sottotitoli_ass(parole_short, t0, velocita, pr.get("gancio_schermo", ""), ass)
        whoosh = effetto("whoosh", lavoro)
        finale = uscita / f"short_{k}.mp4"
        # 1) l'audio a parte, in WAV: voce + whoosh, compressore e limitatore (niente loudnorm, che bufferizza a blocchi)
        audio = lavoro / f"audio{k}.wav"
        ff("-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(voce_acc), "-i", str(whoosh), "-filter_complex",
           "[0:a]aformat=channel_layouts=stereo,highpass=f=70,acompressor=threshold=-20dB:ratio=3:makeup=3[voce];"
           "[1:a]volume=0.8[w];[voce][w]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.8,asetpts=N/SR/TB[a]",
           "-map", "[a]", "-ar", "48000", str(audio))
        controlla_audio(audio, t1 - t0, f"audio dello Short {k}")
        # 2) video verticale con sottotitoli + audio gia' pronto
        ff("-i", str(muto), "-i", str(audio), "-filter_complex",
           f"[0:v]setpts=N/{FPS}/TB,eq=contrast=1.06:saturation=1.12,ass={ass},format=yuv420p[v]",
           "-map", "[v]", "-map", "1:a", "-t", f"{t1 - t0:.3f}", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(finale))
        controlla_video(finale, t1 - t0, f"Short {k}")
        controlla_audio(finale, t1 - t0, f"Short {k}")
        # copertina dal fotogramma piu' forte: il primo filmato o foto vera dello Short
        foto = lavoro / f"f{k}.jpg"
        ff("-ss", "1.5", "-i", str(muto), "-frames:v", "1", str(foto))
        copertina(foto, pr.get("testo_copertina") or pr.get("titolo", ""), uscita / f"copertina_{k}.jpg")
        hashtag = [h if h.startswith("#") else "#" + h for h in pr.get("hashtag", [])]
        if "#shorts" not in [h.lower() for h in hashtag]:
            hashtag.append("#shorts")
        fatti.append({"numero": k, "file": finale.name, "copertina": f"copertina_{k}.jpg", "durata": round(durata(finale), 1),
                      "titolo": pr.get("titolo", "")[:60], "descrizione": pr.get("descrizione", ""), "hashtag": hashtag,
                      "voto": pr.get("voto"), "perche": pr.get("perche", ""), "da_secondo": round(t0, 1)})
        print(f"  Short {k}: {fatti[-1]['durata']}s · voto {pr.get('voto')} · {fatti[-1]['titolo']}")
        if len(fatti) == a.quanti:
            break
    shutil.rmtree(lavoro)
    if len(fatti) < 2:
        sys.exit(f"ERRORE: solo {len(fatti)} Short validi (ne servono almeno 2)")
    migliore = max(fatti, key=lambda x: x.get("voto") or 0)["numero"]
    (uscita / "info.json").write_text(json.dumps({"video": a.video, "consigliato": migliore, "shorts": fatti},
                                                 ensure_ascii=False, indent=1))
    md = [f"# Shorts di {a.video}", "", f"Consigliato dall'agente: **Short {migliore}**", ""]
    for s in fatti:
        md += [f"## Short {s['numero']} · {s['durata']} s · voto {s['voto']}", f"**Titolo:** {s['titolo']}", "",
               f"**Descrizione:** {s['descrizione']}", "", f"**Hashtag:** {' '.join(s['hashtag'])}", "",
               f"*Perche':* {s['perche']}", ""]
    (uscita / "shorts.md").write_text("\n".join(md), encoding="utf-8")
    print(f"Fatto: {len(fatti)} Shorts, consigliato il numero {migliore}")


if __name__ == "__main__":
    main()
