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

import annota  # noqa: F401  (motivo degli stop visibile nell'app)
import argparse
import hashlib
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
        righe.append(f"file '{Path(f).resolve()}'")
        if i < len(file_scene) - 1:
            righe.append(f"file '{silenzio.resolve()}'")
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
    "GEMINI_TTS_MODELLI", "gemini-3.8-flash-tts").split(",") if m.strip()]
# un solo modello per tutti i video: la voce del canale non cambia mai timbro. Se la quota gratuita del giorno
# finisce, la Voce si ferma e riprende il giorno dopo da dove era rimasta (la memoria tiene le scene fatte).
GEMINI_VOCE = os.environ.get("GEMINI_VOCE", "Charon")
STILE_GEMINI = ""  # niente istruzioni nel testo: Gemini le leggeva ad alta voce (12-13 s per scena)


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
             {"model": modello, "input": [{"type": "user_input", "content": [{"type": "text", "text": testo}]}],
              "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": voce}]}}),
            (f"https://generativelanguage.googleapis.com/v1beta/models/{modello}:generateContent",
             {"contents": [{"parts": [{"text": testo}]}],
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
    if "429" in ultimo:
        sys.exit("QUOTA GIORNALIERA della voce esaurita: le scene gia' fatte restano in memoria, "
                 "la Voce riprende domani da dove si e' fermata (stesso modello, stessa voce).")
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


# ---- Memoria della voce: ogni paragrafo gia' generato non si paga mai due volte ----
MEMORIA = Path("output") / "_memoria_voce"
PAUSA_PARAGRAFI = 0.35


def impronta(fornitore, dati, testo):
    """Stessa voce + stesse impostazioni + stesso testo = stessa impronta (vale anche tra video diversi)."""
    chiave = json.dumps([fornitore, dati.get("voice_id") if fornitore == "elevenlabs" else dati.get("voce_gemini", GEMINI_VOCE),
                         MODELLO if fornitore == "elevenlabs" else GEMINI_TTS_MODELLI[0],
                         dati.get("impostazioni_voce") if fornitore == "elevenlabs" else STILE_GEMINI,
                         " ".join(testo.split())], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(chiave.encode()).hexdigest()[:16]


def paragrafi(testo, fornitore="elevenlabs"):
    """Unita' di generazione e di memoria. ElevenLabs si paga a caratteri: si lavora per paragrafi.
    Gemini e' gratis ma ha poche richieste al giorno: una richiesta per scena, e il tono resta continuo."""
    if fornitore == "gemini":
        return [testo.strip()]
    return [x.strip() for x in re.split(r"\n\s*\n", testo) if x.strip()]


def unisci_allineamenti(pezzi):
    """pezzi = [(allineamento, durata)] -> un solo allineamento con i tempi spostati."""
    car, ini, fin, t = [], [], [], 0.0
    for k, (al, d) in enumerate(pezzi):
        if k:
            car.append(" "); ini.append(round(t - PAUSA_PARAGRAFI, 3)); fin.append(round(t, 3))
        car += al["characters"]
        ini += [round(x + t, 3) for x in al["character_start_times_seconds"]]
        fin += [round(x + t, 3) for x in al["character_end_times_seconds"]]
        t += d + PAUSA_PARAGRAFI
    return {"characters": car, "character_start_times_seconds": ini, "character_end_times_seconds": fin,
            "stimati": any(al.get("stimati") for al, _ in pezzi)}


def taglia_extra(mp3, al):
    """Se prima della prima parola del copione (o dopo l'ultima) c'e' altro parlato o silenzio lungo, lo taglia
    e sposta i tempi. Protegge da voci che leggono istruzioni o aggiungono frasi."""
    if not al or not al.get("ascoltati"):
        return al
    ini, fin = al["character_start_times_seconds"], al["character_end_times_seconds"]
    d = durata_mp3(mp3)
    da = max(0.0, ini[0] - 0.15)
    a = min(d, fin[-1] + 0.45)
    if da < 0.6 and d - a < 1.0:
        return al
    print(f"    tagliati {da:.1f}s all'inizio e {d - a:.1f}s alla fine (parlato non nel copione)")
    tmp = mp3.with_name("_taglio.mp3")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{da:.3f}", "-to", f"{a:.3f}", "-i", str(mp3),
                    "-ar", "44100", "-b:a", "128k", str(tmp)], check=True)
    tmp.replace(mp3)
    al["character_start_times_seconds"] = [round(x - da, 3) for x in ini]
    al["character_end_times_seconds"] = [round(x - da, 3) for x in fin]
    al["tagliato"] = [round(da, 2), round(d - a, 2)]
    return al


def genera_paragrafo(fornitore, dati, testo, prima, dopo, chiave_el):
    """Restituisce (mp3 in bytes, allineamento) generando davvero: costa crediti solo con ElevenLabs."""
    tmp = MEMORIA / "_tmp.mp3"
    if fornitore == "gemini":
        salva_mp3(gemini_tts(testo, dati.get("voce_gemini", GEMINI_VOCE)), tmp)
        al = taglia_extra(tmp, tempi_ascoltati(tmp, testo)) or tempi_stimati(testo, durata_mp3(tmp))
    else:
        r = genera_scena(chiave_el, dati["voice_id"], testo, prima, dopo, dati.get("impostazioni_voce"))
        tmp.write_bytes(base64.b64decode(r["audio_base64"]))
        al = r.get("alignment") or r.get("normalized_alignment")
    audio = tmp.read_bytes()
    tmp.unlink()
    return audio, al


# ---- Tempi veri: Whisper ascolta la voce e misura quando viene detta ogni parola ----
_whisper = None


def _norm(w):
    return re.sub(r"[^\w]", "", w.lower())


def tempi_ascoltati(mp3, testo):
    """Allineamento reale parola per parola con Vosk (riconoscimento vocale gratuito, modello italiano).
    Restituisce il formato a caratteri di ElevenLabs, cosi' il resto della catena non cambia.
    Le parole del copione restano scritte giuste: dal riconoscimento si prendono solo i tempi."""
    global _whisper
    cartella = os.environ.get("VOSK_MODELLO", "modelli/vosk-it")
    if not Path(cartella).exists():
        print(f"  (modello Vosk assente in {cartella}: tempi stimati)")
        return None
    from vosk import KaldiRecognizer, Model, SetLogLevel
    SetLogLevel(-1)
    if _whisper is None:
        _whisper = Model(cartella)
    wav = Path(str(mp3) + ".16k.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", "16000", "-ac", "1", "-f", "wav", str(wav)], check=True)
    rec = KaldiRecognizer(_whisper, 16000)
    rec.SetWords(True)
    sentite = []
    with open(wav, "rb") as f:
        f.read(44)
        while True:
            blocco = f.read(8000)
            if not blocco:
                break
            if rec.AcceptWaveform(blocco):
                sentite += [(w["word"], w["start"], w["end"]) for w in json.loads(rec.Result()).get("result", [])]
    sentite += [(w["word"], w["start"], w["end"]) for w in json.loads(rec.FinalResult()).get("result", [])]
    wav.unlink()
    return allinea_parole(testo, sentite, durata_mp3(mp3)) if sentite else None


def allinea_parole(testo, sentite, durata):
    from difflib import SequenceMatcher
    copione = testo.split()
    a, b = [_norm(w) for w in copione], [_norm(w) for w, _, _ in sentite]
    tempi = [None] * len(copione)
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                tempi[i1 + k] = (sentite[j1 + k][1], sentite[j1 + k][2])
        elif op == "replace":
            # stesse parole scritte diversamente ("centomila" / "100.000"): il tratto sentito si divide tra loro
            t0, t1 = sentite[j1][1], sentite[j2 - 1][2]
            passo = (t1 - t0) / (i2 - i1)
            for k in range(i2 - i1):
                tempi[i1 + k] = (t0 + passo * k, t0 + passo * (k + 1))
    # parole non riconosciute: tempi ricavati dalle vicine
    noti = [i for i, t in enumerate(tempi) if t]
    if not noti:
        return None
    for i in range(len(copione)):
        if tempi[i]:
            continue
        prima = max([j for j in noti if j < i], default=None)
        dopo = min([j for j in noti if j > i], default=None)
        t0 = tempi[prima][1] if prima is not None else 0.0
        t1 = tempi[dopo][0] if dopo is not None else durata
        n = (dopo if dopo is not None else len(copione)) - (prima if prima is not None else -1)
        k = i - (prima if prima is not None else -1)
        passo = (t1 - t0) / n
        tempi[i] = (t0 + passo * (k - 1), t0 + passo * k)
    car, ini, fin = [], [], []
    for i, w in enumerate(copione):
        t0, t1 = tempi[i]
        if i:
            car.append(" "); ini.append(round(tempi[i - 1][1], 3)); fin.append(round(t0, 3))
        passo = max(t1 - t0, 0.01) / len(w)
        for j, c in enumerate(w):
            car.append(c); ini.append(round(t0 + passo * j, 3)); fin.append(round(t0 + passo * (j + 1), 3))
    riconosciute = sum(1 for blocco in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() for _ in range(blocco.size))
    return {"characters": car, "character_start_times_seconds": ini, "character_end_times_seconds": fin,
            "stimati": False, "ascoltati": True, "parole_riconosciute": round(riconosciute / len(copione), 3)}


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
    fornitore = os.environ.get("VOCE_FORNITORE", "gemini")
    MEMORIA.mkdir(parents=True, exist_ok=True)
    uscita.mkdir(parents=True, exist_ok=True)

    # cosa serve davvero: una scena si rifa' solo se il suo testo (o la voce) e' cambiato
    piano, nuovi, riusati = [], 0, 0
    for s in da_fare:
        imp_scena = impronta(fornitore, dati, s["testo"])
        info = uscita / f"{s['id']}.json"
        if not a.forza and (uscita / f"{s['id']}.mp3").exists() and info.exists() and \
                json.loads(info.read_text()).get("impronta") == imp_scena and not json.loads(info.read_text()).get("stimati"):
            riusati += len(s["testo"])
            continue
        par = paragrafi(s["testo"], fornitore)
        for k, testo in enumerate(par):
            if (MEMORIA / f"{impronta(fornitore, dati, testo)}.mp3").exists() and not a.forza:
                riusati += len(testo)
            else:
                nuovi += len(testo)
        piano.append((s, imp_scena, par))
    print(f"Video: {dati['video']} · voce: {fornitore} · scene da fare: {len(piano)}")
    print(f"Caratteri da generare: {nuovi} · riusati dalla memoria: {riusati}"
          + (f" (crediti risparmiati: {riusati})" if fornitore == "elevenlabs" else ""))
    if a.prova:
        return
    chiave = os.environ.get("ELEVENLABS_API_KEY")
    if fornitore == "elevenlabs" and nuovi and not chiave:
        sys.exit("Manca ELEVENLABS_API_KEY: va messa nei Secrets di GitHub, non nel codice")

    for s, imp_scena, par in piano:
        pezzi, file_par = [], []
        for k, testo in enumerate(par):
            imp = impronta(fornitore, dati, testo)
            mp3, al_f = MEMORIA / f"{imp}.mp3", MEMORIA / f"{imp}.json"
            if mp3.exists() and al_f.exists() and not a.forza:
                print(f"- {s['id']} §{k + 1}: dalla memoria ({len(testo)} caratteri, gratis)")
            else:
                i = scene.index(s)
                prima = par[k - 1] if k else (scene[i - 1]["testo"] if i > 0 else "")
                dopo = par[k + 1] if k + 1 < len(par) else (scene[i + 1]["testo"] if i < len(scene) - 1 else "")
                print(f"- {s['id']} §{k + 1}: genero {len(testo)} caratteri")
                audio, al = genera_paragrafo(fornitore, dati, testo, prima, dopo, chiave)
                mp3.write_bytes(audio)
                al_f.write_text(json.dumps(al, ensure_ascii=False), encoding="utf-8")
            al = json.loads(al_f.read_text())
            if al.get("stimati"):  # paragrafo vecchio con tempi stimati: si riascolta (gratis, senza rigenerare)
                nuovo = tempi_ascoltati(mp3, testo)
                if nuovo:
                    al = nuovo
                    al_f.write_text(json.dumps(al, ensure_ascii=False), encoding="utf-8")
                    print(f"  {s['id']} §{k + 1}: tempi riascoltati ({int(al['parole_riconosciute'] * 100)}% parole riconosciute)")
            pezzi.append((al, durata_mp3(mp3)))
            file_par.append(mp3)
        unisci(file_par, PAUSA_PARAGRAFI, uscita / f"{s['id']}.mp3")
        al_scena = unisci_allineamenti(pezzi)
        al_scena["impronta"] = imp_scena
        (uscita / f"{s['id']}.json").write_text(json.dumps(al_scena, ensure_ascii=False), encoding="utf-8")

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
