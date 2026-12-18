# YtB.Vid. -AI — Architettura

YtB.Vid. -AI Production Studio è una fabbrica di video gestita da agenti AI. Ogni agente fa un solo lavoro, scrive il risultato nella memoria condivisa e il Cervello (YtB.Vid. -AI Brain) decide chi lavora dopo. L'utente interviene solo nei punti "Tocca a te" e sul video finito.

## Scelte tecniche

| Pezzo | Scelta | Perché |
| --- | --- | --- |
| Lavoratori (agenti) | Python su **GitHub Actions** | Gratis, con ffmpeg, niente server da tenere acceso |
| Memoria persistente e coda | **Supabase (PostgreSQL)** | Produzioni, compiti, risultati degli agenti, idee; la coda è una tabella |
| File (audio, clip, immagini) | Ramo `media` del repository | Gratis; da spostare su Supabase Storage o R2 oltre ~1 GB |
| Cervello | Funzione di orchestrazione + `pg_cron` su Supabase | Legge la coda, avvia l'agente giusto, gestisce errori e ripetizioni |
| AI testo | **Gemini API, piano gratuito** (Google AI Studio); Anthropic come opzione a pagamento | Costo zero; fonti da Wikipedia it+en. Con Anthropic si aggiunge la ricerca web |
| Voce | ElevenLabs | Già operativo |
| Immagini | Pixabay + Wikimedia Commons | Già operativo, licenze registrate |
| Montaggio | ffmpeg (poi Remotion per le grafiche) | Gira su GitHub Actions |
| Dashboard | Next.js + React + TypeScript, statico | Legge Supabase in tempo reale; ospitato gratis |

**Rimandati, non scartati:** FastAPI e Docker. Servono quando ci sarà un server sempre acceso (per esempio rendering pesanti o più canali). Oggi aggiungerebbero costi e manutenzione senza fare niente che GitHub Actions e Supabase non facciano già.

## La squadra (ordine del giro)

| # | Agente | Entra | Esce | Stato |
| --- | --- | --- | --- | --- |
| 0 | Cervello | Coda dei compiti | Avvia l'agente successivo | da fare |
| 1 | Ricercatore | Nicchia del canale | Video anomali, schemi virali, idee; poi fatti con fonti | in costruzione |
| 2 | Sceneggiatore | Idea + ricerca | Copione in 6 parti, titoli, miniatura, controllo fatti | operativo |
| 3 | Regista | Copione | Riprese per scena, titolo, miniatura | da fare |
| 4 | Voce | Copione | MP3 per scena + tempi parola per parola | **operativo** |
| 5 | Archivista | Regia | Foto e clip con licenze, crediti, provino | **operativo** |
| 6 | Montatore | Voce + archivio + regia | Video 16:9 | da fare |
| 7 | Controllo qualità | Tutto | Esito e correzioni, rimanda indietro se serve | da fare |
| 8 | Regista YouTube | Video | Capitoli, scelta dei momenti per gli Short | da fare |
| 9 | Copywriter YouTube | Copione + ricerca | Titoli, descrizione con fonti e crediti, tag | da fare |
| 10 | Ottimizzatore YouTube | Titoli + miniature | Varianti per il test A/B, orario di pubblicazione | da fare |
| 11 | Editor TikTok | Video + tempi | 3 clip 9:16 rifatte, non ritagliate | da fare |
| 12 | Copywriter TikTok | Clip | Testi a schermo, caption, hashtag | da fare |
| 13 | Editor Instagram | Video + tempi | Reel 9:16 e carosello | da fare |
| 14 | Copywriter Instagram | Reel | Didascalie, storie | da fare |

Dopo il Controllo qualità, i rami YouTube, TikTok e Instagram lavorano **in parallelo**.

## Regole

- Ogni agente legge e scrive solo file JSON con un formato fisso: è il contratto tra agenti.
- Nessun dato simulato per dichiarare un'integrazione operativa: un agente è "operativo" solo dopo un'esecuzione reale riuscita.
- Le chiavi stanno solo nei Secrets di GitHub e di Supabase.
- Ogni agente non rifà il lavoro già fatto, a meno che non lo si chieda (risparmio crediti).
- Punti "Tocca a te": scelta dell'idea, approvazione del copione, video finito.

## Fasi

1. Analisi ✅
2. Architettura ✅ (questo documento)
3. Infrastruttura: progetto Supabase, tabelle, chiavi
4. Cervello
5. Ricercatore
6. Squadra di produzione (Sceneggiatore → Controllo qualità)
7. Squadre social
8. Dashboard
9. Automazione giornaliera
10. Test e ottimizzazione, con quattro revisioni: codice, architettura, funzionalità, affidabilità e sicurezza

## Catena automatica (obiettivo finale)

Rroki riceve solo il video finito. Tutto il resto gira da solo:

1. **Ricercatore · trend** (ogni giorno): video virali reali, sceglie l'idea con il punteggio più alto
2. **Ricercatore · fonti**: voci Wikipedia esatte e fonti originali citate (enti, studiosi, PDF)
3. **Sceneggiatore**: copione con gancio, domande aperte sempre chiuse, ogni fatto con fonte
4. **Controllo qualità · copione**: un secondo controllo dei fatti contro la ricerca; se fallisce, il copione torna al Sceneggiatore
5. **Regista**: lista delle riprese per scena
6. **Voce** e **Archivista** in parallelo
7. **Montatore**: video lungo 16:9
8. **Squadra Shorts**: 3 Shorts 9:16 per ogni video (i 3 momenti più forti), ognuno con copertina, titolo, descrizione e hashtag, da cui scegliere il migliore
9. **Copywriter YouTube / TikTok / Instagram**: titoli, descrizioni, tag, hashtag e capitoli
10. **Controllo qualità · finale**: verifica audio, durata, sottotitoli, licenze e crediti
11. **Tocca a te**: un solo controllo, il video finito e i 3 Shorts

Ogni agente passa il lavoro al successivo con `agenti/passa.sh` (workflow_dispatch). Già collegato: Ricercatore → Sceneggiatore.

## Dashboard 3D e agenti personalizzati (richiesta di Rroki)

- **Sala di controllo in 3D** (Three.js nel browser): ogni reparto è una zona con il suo colore (Ricerca, Scrittura,
  Controllo qualità, Produzione, Montaggio, Social). Gli agenti sono personaggi 3D: quando un agente lavora si anima
  alla sua postazione; quando finisce cammina e porta un "pacco" di lavoro all'agente successivo. Gli stati sono
  quelli **reali** dei run su GitHub Actions, non animazioni finte.
- **Agenti aggiunti a piacere**: dalla dashboard si crea un agente scegliendo nome, reparto, istruzioni, da chi
  riceve e a chi passa il lavoro. Viene salvato in `config/agenti.json` e lo esegue un motore generico
  (`agenti/personalizzato.py`, da fare) con Gemini, che legge l'uscita dell'agente precedente e scrive la propria.
- Registro di agenti e reparti: `config/agenti.json`.
