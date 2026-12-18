# YtB.Vid. -AI Production Studio

Fabbrica di video gestita da una squadra di agenti AI: ricerca, copione, regia, voce, immagini, montaggio, controllo qualità e versioni per YouTube, TikTok e Instagram. L'architettura completa è in [ARCHITETTURA.md](ARCHITETTURA.md).

| Cartella | Contenuto |
| --- | --- |
| `agenti/` | il codice degli agenti (YtB.Vid. -AI Agents) |
| `config/canale.json` | nicchia, serie, struttura fissa e regole del canale |
| `voce/` | i copioni divisi in scene, uno per video |
| `regia/` | per ogni video, le immagini da cercare scena per scena |
| `.github/workflows/` | i pulsanti che avviano gli agenti su GitHub |

Le chiavi (ElevenLabs, Pixabay, YouTube, Anthropic) stanno **solo** nei Secrets di GitHub, mai nei file.
I file prodotti (ricerche, audio, immagini, clip) stanno nel ramo `media`.
