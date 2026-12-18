"""YtB.Vid. -AI Voce — agente Voce.

Legge il file delle scene di un video, genera l'audio di ogni scena con ElevenLabs
(con i tempi di ogni parola) e prepara:
  - un MP3 per scena            -> output/<video>/voce/<scena>.mp3
  - i tempi parola per parola    -> output/<video>/voce/<scena>.json
  - la traccia voce completa     -> output/<video>/voce/voce_completa.mp3
  - i tempi di tutto il video    -> output/<video>/voce/tempi.json   (per Montatore e sottotitoli)

La chiave API arriva SOLO dalla variabile d'ambiente ELEVENLABS_API_KEY
(su GitHub: Settings -> Secrets and variables -> Actions). Mai scritta nel codice.

Uso:
  python agenti/voce.py voce/acquedotto_vergine.json                 # tutte le scene
  python agenti/voce.py voce/acquedotto_vergine.json --scene 01-gancio  # solo una scena
  python agenti/voce.py voce/acquedotto_vergine.json --scene 02-archi,03-ingegneria  # più scene
  python agenti/voce.py voce/acquedotto_vergine.json --prova            # nessuna chiamata, solo conteggi
"""

import argparse
import re
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

API = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps"
MODELLO = "eleven_multilingual_v2"
FORMATO = "mp3_44100_128"
IMPOSTAZIONI_VOCE = {          # valori di riserva: di solito arrivano dal file del copione
    "stability": 0.45,
    "similarity_boost": 0.8,
    "style": 0.2,
    "use_speaker_boost": True,
    "speed": 0.92,
}


PAUSA = re.compile(r"\s*<break[^>]*/>\s*")


def senza_pause(testo):
    return PAUSA.sub(" ", testo)


def genera_scena(chiave, voice_id, testo, prima, dopo, impostazioni=None):
    """Chiama ElevenLabs. 'prima' e 'dopo' aiutano a tenere lo stesso tono tra le scene."""
    corpo = {
        "text": testo,
        "model_id": MODELLO,
        "voice_settings": impostazioni or IMPOSTAZIONI_VOCE,
    }
    if prima:
        corpo["previous_text"] = senza_pause(prima)[-500:]
    if dopo:
        corpo["next_text"] = senza_pause(dopo)[:500]

    for tentativo in range(3):
        r = requests.post(
            API.format(voice_id=voice_id),
            params={"output_format": FORMATO},
            headers={"xi-api-key": chiave, "Content-Type": "application/json"},
            json=corpo,
            timeout=180,
        )
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503):
            attesa = 10 * (tentativo + 1)
            print(f"  ElevenLabs occupato ({r.status_code}), riprovo tra {attesa}s")
            time.sleep(attesa)
            continue
        # errori che non si risolvono riprovando: chiave, crediti, voce sbagliata
        sys.exit(f"ERRORE ElevenLabs {r.status_code}: {r.text[:300]}")
    sys.exit("ERRORE: ElevenLabs non risponde dopo 3 tentativi")


def parole_da_caratteri(allineamento, inizio_scena):
    """Trasforma i tempi per carattere in tempi per parola, spostati all'inizio della scena."""
    car = allineamento["characters"]
    ini = allineamento["character_start_times_seconds"]
    fin = allineamento["character_end_times_seconds"]
    parole, attuale, t0, t1 = [], "", None, None
    for c, a, b in zip(car, ini, fin):
        if c.isspace():
            if attuale:
                parole.append({"parola": attuale, "da": round(t0 + inizio_scena, 3), "a": round(t1 + inizio_scena, 3)})
            attuale, t0 = "", None
            continue
        if t0 is None:
            t0 = a
        attuale += c
        t1 = b
    if attuale:
        parole.append({"parola": attuale, "da": round(t0 + inizio_scena, 3), "a": round(t1 + inizio_scena, 3)})
    return [p for p in parole if not (p["parola"].startswith("<") or "time=" in p["parola"] or p["parola"].endswith("/>"))]


def durata_mp3(percorso):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(percorso)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def unisci(file_scene, pausa, destinazione):
    """Unisce le scene con una pausa di silenzio tra l'una e l'altra."""
    cartella = destinazione.parent
    silenzio = cartella / "_silenzio.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
         "-t", str(pausa), "-b:a", "128k", str(silenzio)],
        check=True,
    )
    lista = cartella / "_lista.txt"
    righe = []
    for i, f in enumerate(file_scene):
        righe.append(f"file '{f.name}'")
        if i < len(file_scene) - 1:
            righe.append(f"file '{silenzio.name}'")
    lista.write_text("\n".join(righe), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lista),
         "-ar", "44100", "-b:a", "128k", str(destinazione)],
        check=True,
    )
    lista.unlink()
    silenzio.unlink()


# ---- Voce gratuita: Gemini TTS (piano gratuito di Google AI Studio, chiave GEMINI_API_KEY) ----
GEMINI_TTS_MODELLI = [m.strip() for m in os.environ.get(
    "GEMINI_TTS_MODELLI", "gemini-3.8-flash-tts,gemini-3.8-flash-lite-tts,gemini-3.1-flash-tts-preview").split(",") if m.strip()]
GEMINI_VOCE = os.environ.get("GEMINI_VOCE", "Charon")
STILE_GEMINI = ("Leggi in italiano come il narratore di un documentario YouTube di successo: voce calda e sicura, "
                "ritmo coinvolgente, pause brevi dopo le frasi a effetto, enfasi sui numeri. Testo da leggere:\n\n")


def _trova_audio(dati):
    """Cerca nella risposta il primo blocco audio in base64 (formati diversi tra le versioni dell'API)."""
    if isinstance(dati, dict):
        for k in ("data", "audio", "audioContent"):
            v = dati.get(k)
            if isinstance(v, str) and len(v) > 1000:
                return v
        for v in dati.values():
            t = _trova_audio(v)
            if t:
                return t
    elif isinstance(dati, list):
        for v in dati:
            t = _trova_audio(v)
            if t:
                return t
    return None


def gemini_tts(testo, voce):
    chiave = os.environ.get("GEMINI_API_KEY")
    if not chiave:
        sys.exit("Manca GEMINI_API_KEY nei Secrets di GitHub")
    ultimo = ""
    for modello in GEMINI_TTS_MODELLI:
        richieste = [
            ("https://generativelanguage.googleapis.com/v1beta/interactions",
             {"model": modello, "input": [{"type": "user_input", "content": [{"type": "text", "text": STILE_GEMINI + testo}]}],
              "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": voce}]}}),
            (f"https://generativelanguage.googleapis.com/v1beta/models/{modello}:generateContent",
             {"contents": [{"parts": [{"text": STILE_GEMINI + testo}]}],
              "generationConfig": {"responseModalities": ["AUDIO"],
                                   "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voce}}}}}),
        ]
        for url, corpo in richieste:
            for tentativo in range(3):
                r = requests.post(url, headers={"x-goog-api-key": chiave, "Content-Type": "application/json"},
                                  json=corpo, timeout=300)
                if r.status_code in (500, 502, 503, 504) or (r.status_code == 429 and "PerMinute" in r.text):
                    time.sleep(20 * (tentativo + 1))
                    continue
                break
            if r.status_code == 200:
                audio = _trova_audio(r.json())
                if audio:
                    print(f"  voce Gemini: {modello}, voce {voce}")
                    return base64.b64decode(audio)
                ultimo = f"{modello}: risposta senza audio"
            else:
                try:
                    ultimo = f"{modello} HTTP {r.status_code}: {r.json()['error']['message'][:160]}"
                except Exception:
                    ultimo = f"{modello} HTTP {r.status_code}: {r.text[:160]}"
            print(f"  {ultimo}")
    sys.exit(f"ERRORE voce Gemini: {ultimo}")


def salva_mp3(audio, destinazione):
    """L'audio arriva come WAV o PCM 24 kHz mono 16 bit: diventa MP3."""
    grezzo = destinazione.with_suffix(".raw")
    grezzo.write_bytes(audio)
    if audio[:4] == b"RIFF":
        ingresso = ["-i", str(grezzo)]
    else:
        ingresso = ["-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(grezzo)]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ingresso, "-ar", "44100", "-b:a", "128k", str(destinazione)], check=True)
    grezzo.unlink()


def tempi_stimati(testo, durata):
    """Gemini non da' i tempi parola per parola: li stima distribuendo la durata sui caratteri,
    con piu' peso alla punteggiatura (pause). Stesso formato dei tempi di ElevenLabs."""
    pesi = [6.0 if c in ".!?" else 3.0 if c in ",;:" else 1.6 if c == "\n" else 1.0 for c in testo]
    scala = durata / sum(pesi)
    ini, fin, t = [], [], 0.0
    for w in pesi:
        ini.append(round(t, 3))
        t += w * scala
        fin.append(round(t, 3))
    return {"characters": list(testo.replace("\n", " ")), "character_start_times_seconds": ini,
            "character_end_times_seconds": fin, "stimati": True}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("file_scene")
    p.add_argument("--scene", help="una o più scene separate da virgola (es. 02-archi,03-ingegneria)")
    p.add_argument("--prova", action="store_true", help="nessuna chiamata: mostra solo i caratteri che userebbe")
    p.add_argument("--forza", action="store_true", help="rigenera anche le scene che esistono già (costa crediti)")
    a = p.parse_args()

    dati = json.loads(Path(a.file_scene).read_text(encoding="utf-8"))
    scene = dati["scene"]
    scelte = [x.strip() for x in (a.scene or "").split(",") if x.strip()]
    sconosciute = [x for x in scelte if x not in {s["id"] for s in scene}]
    if sconosciute:
        sys.exit(f"Scene non trovate: {', '.join(sconosciute)}")
    da_fare = [s for s in scene if not scelte or s["id"] in scelte]

    uscita = Path("output") / dati["video"] / "voce"
    if not a.forza:
        gia_fatte = [s["id"] for s in da_fare if (uscita / f"{s['id']}.mp3").exists()]
        if gia_fatte:
            print(f"Già generate, le salto (usa --forza per rifarle): {', '.join(gia_fatte)}")
        da_fare = [s for s in da_fare if s["id"] not in gia_fatte]

    caratteri = sum(len(s["testo"]) for s in da_fare)
    print(f"Video: {dati['video']} · scene: {len(da_fare)} · caratteri (circa crediti): {caratteri}")
    if a.prova:
        return

    fornitore = os.environ.get("VOCE_FORNITORE", "gemini")
    print(f"Voce: {fornitore}")
    uscita.mkdir(parents=True, exist_ok=True)
    if fornitore == "gemini":
        for s in da_fare:
            print(f"- {s['id']}: genero {len(s['testo'])} caratteri (gratis)")
            mp3 = uscita / f"{s['id']}.mp3"
            salva_mp3(gemini_tts(s["testo"], dati.get("voce_gemini", GEMINI_VOCE)), mp3)
            (uscita / f"{s['id']}.json").write_text(
                json.dumps(tempi_stimati(s["testo"], durata_mp3(mp3)), ensure_ascii=False), encoding="utf-8")
        da_fare = []

    chiave = os.environ.get("ELEVENLABS_API_KEY")
    if da_fare and not chiave:
        sys.exit("Manca ELEVENLABS_API_KEY: va messa nei Secrets di GitHub, non nel codice")

    for s in da_fare:
        i = scene.index(s)
        prima = scene[i - 1]["testo"] if i > 0 else ""
        dopo = scene[i + 1]["testo"] if i < len(scene) - 1 else ""
        print(f"- {s['id']}: genero {len(s['testo'])} caratteri")
        r = genera_scena(chiave, dati["voice_id"], s["testo"], prima, dopo, dati.get("impostazioni_voce"))
        (uscita / f"{s['id']}.mp3").write_bytes(base64.b64decode(r["audio_base64"]))
        (uscita / f"{s['id']}.json").write_text(
            json.dumps(r.get("alignment") or r.get("normalized_alignment"), ensure_ascii=False), encoding="utf-8"
        )

    # Traccia completa e tempi: solo quando esistono tutte le scene
    file_scene = [uscita / f"{s['id']}.mp3" for s in scene]
    if not all(f.exists() for f in file_scene):
        print("Scene mancanti: traccia completa non creata (normale se hai generato una sola scena)")
        return

    pausa = dati.get("pausa_tra_scene_secondi", 0.8)
    tempi, t = {"video": dati["video"], "scene": []}, 0.0
    for s, f in zip(scene, file_scene):
        allin = json.loads((uscita / f"{s['id']}.json").read_text(encoding="utf-8"))
        d = durata_mp3(f)
        tempi["scene"].append({"id": s["id"], "da": round(t, 3), "a": round(t + d, 3),
                               "parole": parole_da_caratteri(allin, t)})
        t += d + pausa
    tempi["durata_totale"] = round(t - pausa, 3)

    unisci(file_scene, pausa, uscita / "voce_completa.mp3")
    (uscita / "tempi.json").write_text(json.dumps(tempi, ensure_ascii=False, indent=1), encoding="utf-8")
    m, sec = divmod(int(tempi["durata_totale"]), 60)
    print(f"Fatto: voce_completa.mp3 ({m}:{sec:02d}) e tempi.json")


if __name__ == "__main__":
    main()
