#!/usr/bin/env python3
"""YtB.Vid. -AI - sigla del canale: intro (2,5 s) e outro (12 s) nello stile "tavolo".

Si creano una volta sola e restano nella cartella assets/: il Montatore le attacca a ogni video.
  python agenti/sigla.py
L'outro lascia liberi i due riquadri a destra per la "schermata finale" di YouTube (video consigliato + iscriviti).
"""
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
from motion import F_MONO, F_SERIF, F_TITOLO, OW, OH, FPS, ROSSO, BIANCO, GRIGIO, SFONDO, ease, font, grana, vignetta  # noqa: E402

RADICE = Path(__file__).resolve().parent.parent
ASSETS = RADICE / "assets"


def tavolo_vuoto():
    img = Image.new("RGB", (OW, OH), SFONDO)
    d = ImageDraw.Draw(img)
    for x in range(0, OW, 96):
        d.line([(x, 0), (x, OH)], fill=(24, 28, 31))
    for y in range(0, OH, 96):
        d.line([(0, y), (OW, y)], fill=(24, 28, 31))
    return np.array(img)[:, :, ::-1].copy()


def testo(img, t, f, xy, colore, alfa=1.0, anchor="mm"):
    strato = Image.new("RGBA", (OW, OH), (0, 0, 0, 0))
    ImageDraw.Draw(strato).text(xy, t, font=f, fill=(*colore, int(255 * alfa)), anchor=anchor)
    a = np.array(strato)
    m = a[:, :, 3:4].astype(np.float32) / 255
    img[:] = (img * (1 - m) + a[:, :, 2::-1] * m).astype(np.uint8)


def scrivi(frames_fn, secondi, uscita, suono):
    tmp = uscita.with_suffix(".muto.mp4")
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}", "-r", str(FPS),
                          "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p", str(tmp)], stdin=subprocess.PIPE)
    vig, rum = vignetta(), grana(3)
    for i in range(int(secondi * FPS)):
        f = frames_fn(i / FPS).astype(np.float32) * vig
        g = cv2.resize(rum[i % 6], (OW, OH), interpolation=cv2.INTER_NEAREST)
        p.stdin.write(np.clip(f + g[:, :, None], 0, 255).astype(np.uint8).tobytes())
    p.stdin.close()
    p.wait()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-f", "lavfi", "-i", suono, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-t", f"{secondi}", str(uscita)], check=True)
    tmp.unlink()


def intro():
    base = tavolo_vuoto()

    def frame(t):
        img = base.copy()
        e = ease(t / 0.9)
        # linea rossa che si disegna e poi il nome che sale
        x0, x1 = OW / 2 - 330, OW / 2 - 330 + 660 * ease(t / 0.6)
        cv2.line(img, (int(x0), OH // 2 + 70), (int(x1), OH // 2 + 70), (52, 58, 226), 4, cv2.LINE_AA)
        a = ease((t - 0.25) / 0.6) * (1 - ease((t - 2.1) / 0.4))
        f = font(F_TITOLO, 150)
        w1, w2 = f.getlength("YtB.Vid. "), f.getlength("-AI")
        x = OW / 2 - (w1 + w2) / 2
        testo(img, "YtB.Vid. ", f, (x, OH / 2 - 20 + 20 * (1 - e)), BIANCO, a, anchor="lm")
        testo(img, "-AI", f, (x + w1, OH / 2 - 20 + 20 * (1 - e)), ROSSO, a, anchor="lm")
        testo(img, "STORIE VERE · INGEGNERIA · LUOGHI", font(F_MONO, 30), (OW / 2, OH / 2 + 125), GRIGIO, ease((t - 0.7) / 0.6) * (1 - ease((t - 2.1) / 0.4)))
        return img
    # suono: colpo basso + fruscio che sale
    suono = ("aevalsrc='0.6*sin(2*PI*55*t)*exp(-3*t)+0.25*sin(2*PI*110*t)*exp(-5*t)+0.08*(random(0)-0.5)*exp(-2*(t-0.3)*(t-0.3)*8)'"
             ":s=48000:d=2.5,afade=t=out:st=2.0:d=0.5")
    scrivi(frame, 2.5, ASSETS / "intro.mp4", suono)


def outro():
    base = tavolo_vuoto()

    def frame(t):
        img = base.copy()
        e = ease(t / 0.8)
        testo(img, "Grazie per aver guardato", font(F_SERIF, 92), (120, 330 + 20 * (1 - e)), BIANCO, e, anchor="lm")
        testo(img, "La prossima storia vera è già qui a destra.", font(F_MONO, 34), (124, 430), GRIGIO, ease((t - 0.5) / 0.6), anchor="lm")
        testo(img, "ISCRIVITI", font(F_TITOLO, 64), (124, 620), ROSSO, ease((t - 0.9) / 0.6), anchor="lm")
        testo(img, "un nuovo documentario ogni settimana", font(F_MONO, 30), (124, 690), GRIGIO, ease((t - 1.1) / 0.6), anchor="lm")
        # riquadri liberi per la schermata finale di YouTube (video consigliato e pulsante iscriviti)
        k = ease((t - 0.3) / 0.8)
        cv2.rectangle(img, (1050, 250), (1050 + int(740 * k), 666), (70, 70, 70), 2, cv2.LINE_AA)
        cv2.circle(img, (1420, 860), int(130 * k), (70, 70, 70), 2, cv2.LINE_AA)
        cv2.line(img, (124, 760), (124 + int(560 * ease((t - 1.2) / 0.8)), 760), (52, 58, 226), 3, cv2.LINE_AA)
        testo(img, "YtB.Vid. -AI", font(F_TITOLO, 40), (124, 980), (90, 96, 100), 1.0, anchor="lm")
        return img
    suono = "aevalsrc='0.12*sin(2*PI*110*t)*exp(-0.4*t)+0.08*sin(2*PI*164.8*t)*exp(-0.35*t)+0.06*sin(2*PI*220*t)*exp(-0.5*t)':s=48000:d=12,afade=t=in:d=0.5,afade=t=out:st=10:d=2"
    scrivi(frame, 12, ASSETS / "outro.mp4", suono)


if __name__ == "__main__":
    ASSETS.mkdir(exist_ok=True)
    intro()
    outro()
    print("Sigla pronta: assets/intro.mp4, assets/outro.mp4")
