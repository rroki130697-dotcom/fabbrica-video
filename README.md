# Fabbrica Video

Agenti che producono i video del canale. Ogni agente fa un solo lavoro e passa il risultato al successivo.

| Cartella | Contenuto |
| --- | --- |
| `agenti/` | il codice degli agenti (oggi: Voce) |
| `voce/` | i copioni divisi in scene, uno per video |
| `.github/workflows/` | i pulsanti che fanno partire gli agenti su GitHub |

Le chiavi (ElevenLabs, Pexels, Claude) stanno **solo** nei Secrets di GitHub, mai nei file.
