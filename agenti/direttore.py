#!/usr/bin/env python3
"""YtB.Vid. -AI - Direttore (il "cervello" che fa partire tutto da solo).

Ogni pochi giorni:
  1. prende l'ultima analisi dei video virali del Ricercatore (output/_ricerca/trend_*.json),
  2. sceglie l'idea con il punteggio piu' alto che non abbiamo ancora fatto (output/_direttore/storico.json),
  3. fa partire la catena: Ricercatore (fonti) -> Sceneggiatore -> ... -> video finito + Shorts.
Non parte se una produzione e' ancora in corso, cosi' non si accavallano e non si spreca la quota gratuita.

  python agenti/direttore.py            -> sceglie e avvia
  python agenti/direttore.py --prova    -> dice solo cosa sceglierebbe
"""
import annota  # noqa: F401  (motivo degli stop visibile nell'app)
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from difflib import SequenceMatcher
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "rroki130697-dotcom/fabbrica-video")
CATENA = ("ricercatore.yml", "sceneggiatore.yml", "controllo-copione.yml", "regista.yml", "archivista.yml", "voce.yml",
          "montatore.yml", "shorts.yml")
STORICO = Path("output/_direttore/storico.json")


def gh(*args):
    r = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[:300])
    return json.loads(r.stdout or "{}")


def produzione_in_corso():
    for wf in CATENA:
        for stato in ("in_progress", "queued"):
            d = gh(f"repos/{REPO}/actions/workflows/{wf}/runs?status={stato}&per_page=1")
            if d.get("total_count"):
                return wf
    return None


def slug(t):
    t = re.sub(r"[àáâ]", "a", t.lower())
    t = re.sub(r"[èéê]", "e", t)
    t = re.sub(r"[ìí]", "i", t)
    t = re.sub(r"[òó]", "o", t)
    t = re.sub(r"[ùú]", "u", t)
    return "_".join(re.sub(r"[^a-z0-9 ]+", " ", t).split()[:5])[:40]


def parole_chiave(t):
    return {w[:6] for w in re.findall(r"[a-zà-ù]{5,}", t.lower())} - {"perche", "quando", "davve", "segre", "storia", "incre"}


def simile(a, b):
    """Stesso argomento se il titolo e' quasi uguale o se condividono almeno 2 parole importanti."""
    return SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.6 or len(parole_chiave(a) & parole_chiave(b)) >= 2


def scegli(analisi, storico):
    fatti = [s["titolo"] for s in storico if s.get("titolo")]
    idee = sorted(analisi.get("idee", []), key=lambda x: -(x.get("punteggio") or 0))
    for idea in idee:
        titolo = idea.get("titolo_lavoro", "")
        if titolo and not any(simile(titolo, f) for f in fatti):
            return idea
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--prova", action="store_true")
    p.add_argument("--parole", default=os.environ.get("PAROLE", "1000"))
    a = p.parse_args()
    trend = sorted(Path("output/_ricerca").glob("trend_*.json"))
    if not trend:
        sys.exit("ERRORE: nessuna analisi dei video virali: il Ricercatore (trend) deve girare prima")
    analisi = json.loads(trend[-1].read_text())
    storico = json.loads(STORICO.read_text()) if STORICO.exists() else []
    # anche i video gia' prodotti a mano contano come fatti
    gia_prodotti = [{"titolo": json.loads(c.read_text()).get("titolo_lavoro", "")} for c in Path("output").glob("*/copione.json")]
    gia_prodotti += [{"titolo": json.loads(c.read_text()).get("idea", "")} for c in Path("output").glob("*/ricerca.json")]
    idea = scegli(analisi, storico + [g for g in gia_prodotti if g["titolo"]])
    if not idea:
        sys.exit("ERRORE: tutte le idee dell'ultima analisi sono gia' state fatte: serve una nuova analisi dei trend")
    nome = f"{slug(idea['titolo_lavoro'])}_{dt.date.today():%m%d}"
    testo_idea = f"{idea['titolo_lavoro']}. {idea.get('domanda_gancio', '')}".strip()
    print(f"Idea scelta [{idea.get('punteggio')}]: {idea['titolo_lavoro']}\n  perche': {idea.get('perche_funziona', '')}\n  nome: {nome}")
    if a.prova:
        return
    occupato = produzione_in_corso()
    if occupato:
        print(f"Una produzione e' ancora in corso ({occupato}): riprovo alla prossima occasione")
        return
    subprocess.run(["gh", "workflow", "run", "ricercatore.yml", "--ref", "main", "-f", "compito=fonti", "-f", f"video={nome}",
                    "-f", f"idea={testo_idea}", "-f", f"parole={a.parole}", "-f", "catena=true"], check=True)
    storico.append({"data": dt.date.today().isoformat(), "nome": nome, "titolo": idea["titolo_lavoro"],
                    "punteggio": idea.get("punteggio"), "analisi": trend[-1].name})
    STORICO.parent.mkdir(parents=True, exist_ok=True)
    STORICO.write_text(json.dumps(storico, ensure_ascii=False, indent=1))
    print(f"Catena avviata: {nome}")


if __name__ == "__main__":
    main()
