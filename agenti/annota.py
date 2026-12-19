"""Su GitHub Actions trasforma il motivo di ogni stop in un'annotazione che l'app legge e spiega."""
import os
import sys

# Su GitHub Actions il motivo di ogni stop diventa un'annotazione: l'app lo legge e lo spiega nella finestra dell'agente
if os.environ.get("GITHUB_ACTIONS"):
    _esci_vero = sys.exit

    def _esci(motivo=None):
        if isinstance(motivo, str):
            print("::error title=Motivo dello stop::" + motivo.replace("\n", " ")[:900], flush=True)
        _esci_vero(motivo)
    sys.exit = _esci
    _hook_vero = sys.excepthook

    def _hook(tipo, valore, tb):
        print(f"::error title=Errore imprevisto::{tipo.__name__}: {str(valore)[:800]}", flush=True)
        _hook_vero(tipo, valore, tb)
    sys.excepthook = _hook
