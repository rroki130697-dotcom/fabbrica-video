#!/usr/bin/env python3
"""YtB.Vid. -AI - Supervisore.

Ogni ora controlla tutti gli agenti:
  - errore passeggero (server AI sovraccarico, risposta rotta, rete, tempo scaduto) -> rilancia il lavoro (max 2 volte)
  - quota gratuita finita -> rilancia dopo il ripristino della quota (alle 08:00 UTC)
  - errore di codice o di chiavi -> lo segnala a Claude, che lo corregge nel controllo giornaliero
Scrive il rapporto in output/_supervisore/rapporto.json: l'app lo mostra nella Sala di controllo.
"""
import annota  # noqa: F401
import datetime as dt
import json
import os
import subprocess
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "rroki130697-dotcom/fabbrica-video")
PASSEGGERI = ("503", "500", "502", "504", "high demand", "overloaded", "json non valido", "non in json", "timed out", "timeout",
              "connection", "temporarily", "try again", "deployment failed", "rpc failed", "reset by peer", "risposta senza audio")
QUOTA = ("429", "quota", "resource_exhausted", "rate limit")
CHIAVI = ("401", "403", "api key", "permission", "unauthorized", "secrets")


def gh(*args, metodo=None):
    cmd = ["gh", "api", *args] + (["-X", metodo] if metodo else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[:300])
    return json.loads(r.stdout or "{}")


def motivo(run):
    testi = []
    for job in gh(f"repos/{REPO}/actions/runs/{run['id']}/jobs").get("jobs", []):
        if job.get("conclusion") != "failure":
            continue
        passo = next((s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"), "")
        testi.append(f"passo: {passo}")
        try:
            for a in gh(f"repos/{REPO}/check-runs/{job['id']}/annotations"):
                if "Node.js 20" not in a.get("message", ""):
                    testi.append(a["message"])
        except RuntimeError:
            pass
    return " | ".join(testi)[:600]


def main():
    adesso = dt.datetime.now(dt.timezone.utc)
    dal = (adesso - dt.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = gh(f"repos/{REPO}/actions/runs?per_page=100&created=>={dal}").get("workflow_runs", [])
    runs = [r for r in runs if r["name"] != "YtB.Vid. -AI Supervisore"]
    problemi, azioni, in_corso = [], [], []
    for r in runs:
        if r["status"] != "completed":
            in_corso.append(r["name"])
            continue
        if r["conclusion"] != "failure":
            continue
        # gia' risolto se lo stesso agente dopo e' andato bene
        if any(x["workflow_id"] == r["workflow_id"] and x["conclusion"] == "success" and x["created_at"] > r["created_at"] for x in runs):
            continue
        m = motivo(r)
        basso = m.lower()
        voce = {"agente": r["name"], "quando": r["created_at"], "tentativo": r.get("run_attempt", 1), "motivo": m, "link": r["html_url"]}
        if any(k in basso for k in QUOTA):
            ripristino = adesso.replace(hour=8, minute=0, second=0, microsecond=0)
            fallito = dt.datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
            if adesso >= ripristino > fallito and r.get("run_attempt", 1) < 4:
                gh(f"repos/{REPO}/actions/runs/{r['id']}/rerun-failed-jobs", metodo="POST")
                azioni.append(f"{r['name']}: quota ripristinata, rilanciato")
            else:
                voce["tipo"] = "quota"
                voce["cosa_faccio"] = "aspetto il ripristino della quota gratuita (08:00 UTC) e lo rilancio"
                problemi.append(voce)
        elif any(k in basso for k in PASSEGGERI) and not any(k in basso for k in CHIAVI):
            if r.get("run_attempt", 1) < 3:
                gh(f"repos/{REPO}/actions/runs/{r['id']}/rerun-failed-jobs", metodo="POST")
                azioni.append(f"{r['name']}: errore passeggero, rilanciato (tentativo {r.get('run_attempt', 1) + 1})")
            else:
                voce["tipo"] = "ripetuto"
                voce["cosa_faccio"] = "fallito 3 volte: lo segnalo a Claude"
                problemi.append(voce)
        else:
            voce["tipo"] = "chiavi" if any(k in basso for k in CHIAVI) else "codice"
            voce["cosa_faccio"] = "serve una correzione: lo segnalo a Claude"
            problemi.append(voce)
    stato = "errore" if any(p["tipo"] in ("codice", "chiavi", "ripetuto") for p in problemi) else ("attesa" if problemi else "ok")
    rapporto = {"aggiornato": adesso.isoformat(timespec="minutes"), "stato": stato, "in_corso": sorted(set(in_corso)),
                "azioni": azioni, "problemi": problemi}
    p = Path("output/_supervisore/rapporto.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rapporto, ensure_ascii=False, indent=1))
    print(f"Stato: {stato} · in corso: {', '.join(rapporto['in_corso']) or 'niente'}")
    for x in azioni:
        print("  azione: " + x)
    for x in problemi:
        print(f"  problema [{x['tipo']}] {x['agente']}: {x['motivo'][:160]}")


if __name__ == "__main__":
    main()
