# Istruzioni per Claude — Auto Edit & Post

## Cosa non toccare
- `pagine/*/stato.json`: lo scrive il bot. Togliere un id da `usati` fa ripubblicare quel reel.
- Le pagine con `attiva: false` (PijamaMania, Doni di Natale…): si riaccendono solo se lo chiede Yasso.
- `esegui` e `subito` pubblicano davvero: da una sessione solo se Yasso lo chiede.
- Chiavi, token e cookie: solo nei Secrets di GitHub, mai in un file, in un commit o in un log (il repo è pubblico).
  Nei workflow si elencano uno per uno, mai `toJSON(secrets)`. Una chiave finita nel repo va rigenerata: cancellarla non basta.

## Quando un lavoro è finito
1. Provato davvero: il comando gira, oppure il reel è stato guardato (testo leggibile, non in cima, audio a tempo).
2. `git fetch origin main`, poi `python revisore.py`: nessun BLOCCO.
3. Se cambia il codice del bot, gli orari o i token: anche l'agente `revisore` (.claude/agents/), che non ha scritto le modifiche.
   Per soli testi, caption o reel nuovi basta lo script, così si risparmia utilizzo.
4. Dopo il push, il turno successivo è partito e ha salvato "pubblicazioni …". Se non si può aspettare, dirlo a Yasso.

Se la stessa correzione fallisce due volte: fermarsi e dire qual è secondo te il vero problema.

## Errori già successi
| Quando | Cosa | Come si evita |
|---|---|---|
| 19/11 | Workflow cambiato da una sessione: pagine ferme | I workflow li cambia solo Yasso |
| 04/12 | Token rigenerato senza tutti i permessi: PijamaMania ferma | Dopo ogni token nuovo, comando `verifica` |
| 06/12 | Sveglia ferma per un errore 502, scoperta il 29/12 | A inizio lavoro guardare se l'ultima Sveglia gira |
| 28/12 | Push durante un turno: stesso reel uscito 2-3 volte | `revisore.py` blocca se il repo è indietro o lo stato perde reel |
| 29/12 | `toJSON(secrets)` in pubblica.yml: GitHub ferma tutto | Secret elencati uno per uno |

Una correzione di Yasso che vale anche in futuro diventa una regola qui. Tenere il file sotto le 200 righe: se cresce, accorciare.

## Commit: firma SEMPRE come il bot
Il repo è pubblico: se l'ultimo commit su `main` ha un autore esterno (es. `Claude <noreply@anthropic.com>`),
GitHub mette in "attesa di approvazione" tutte le esecuzioni di Pubblica Reel e Sveglia e i turni saltano.
Yasso non può approvarle ogni volta a mano.

Prima di ogni commit:

    git config user.name "auto-edit-post"
    git config user.email "auto-edit-post@users.noreply.github.com"

Nei messaggi di commit NON aggiungere trailer `Co-Authored-By: Claude <noreply@anthropic.com>`
(GitHub lo collega all'utente esterno "claude"). Va bene la riga `Claude-Session: <link>`.

## Mai modificare .github/workflows da una sessione Claude
Se un commit spinto da qui cambia un file in `.github/workflows/` (es. `python piattaforma.py cron`),
GitHub mette in "action_required" ogni esecuzione di Pubblica Reel e la pubblicazione si ferma su TUTTE le pagine
(successo il 19/11/2026, risolto ripristinando pubblica.yml). La sveglia legge già gli orari da `pagine/*/pagina.yaml`:
dopo aver cambiato orari non serve `cron`; se servono gli orari di riserva, li aggiorna Yasso dal sito GitHub.

## Parti sgranate: il testo va sempre sopra
Quando arrivano clip nuove prese da altri video (TikTok/IG, scritte tolte), prima di scrivere le ricette:
`python controlla_clip.py <pagina> <inizio nome>`, guarda i fogli in analisi/sgranature/ e segna ogni parte
sgranata / scritta / emoji residua in `clip_originali/<pagina>/sgranature.yaml` (scritte ed emoji residue = `forte: true`,
così il testo esce evidenziato). monta.py poi mette il testo lì sopra da solo. Non salvare analisi/sgranature/ nel repo.

## Testi: niente frasi su tempi di ordine/consegna
Mai più nei testi/cta frasi tipo "Ordinate alle 2 di notte, arrivate oggi" o "arrivate in 24h", "consegna lampo", "ordinato ieri, arrivato oggi":
niente storie sull'ordine o sulla velocità di spedizione (i competitor virali non le usano mai). Rimossa cp45 il 21/11/2026.

## Standard dei reel nuovi: 60 fps + a tempo di musica (scelto da Yasso il 27/12/2026)
Ogni ricetta nuova, su tutte le pagine, ha `fps: 60`, `a_tempo: true`, `audio:` e `battute:` (formato spiegato in tempo.py):
1. `python tempo.py analizza <canzone>` → il drop cade sul taglio hook → prodotto, gli altri tagli sulle battute.
2. `python sessanta_fps.py <pagina> <clip>` → crea le versioni `_60fps.mp4` (RIFE, gratis). Guardare qualche fotogramma prima di salvarle.
Uscita sempre 1080x1920: niente 4K (le API di Meta accettano al massimo 1920 px di larghezza).
Se la canzone è troppo corta o l'hook supera l'intro prima del drop, cambiare canzone o accorciare l'hook.
I reel già montati e in coda non si rifanno.

## Suoni: mai sempre gli stessi (chiesto da Yasso il 28/12/2026)
- Prima di scrivere `audio:` in una ricetta: `python suoni.py scegli <pagina>` (brani meno usati su TUTTE le pagine).
  Non più di 2-3 reel della stessa infornata sullo stesso brano. `python suoni.py stato` mostra quanto è uscito ogni brano.
- Brani natalizi, con parlato o scartati: segnarli in `audio_comuni/etichette.yaml` (i natalizi escono solo 10/11 - 25/12).
- Dopo `metti-audio`, e prima del push: `python suoni.py verifica <pagina>`. Ogni taglio deve cadere su un colpo che si sente
  (tempo_audio.json a volte segna battute mute: Dfsgh1CIpAO ne aveva una a -275 ms). Se esce ⚠: `python suoni.py cambia <pagina> <id>`.
- Per rinfrescare la musica di reel già in coda senza rimontarli: `python suoni.py cambia <pagina> --tieni 4`.
- Brani nuovi (ogni 2 settimane circa): dal catalogo ufficiale di Instagram, NON da TikTok (yt-dlp dà solo 32-64 kbps, suona male).
  1. Tendenze viste dai nostri account: `pagine/_ricerca/audio_tendenza.json` (aggiornato ogni giorno). Le hit famose non sono in
     `music` (solo catalogo libero): cercarle tra i suoni originali.
  2. Righe in `pagine/_audio_nuovi/cerca.txt` (`nome | id:123` oppure `nome | titolo | originale`), push: al turno dopo ci sono i ritagli.
  3. Controllo: tenere solo quelli senza parlato/rumori (inaSpeechSegmenter), con banda oltre 15,5 kHz e titolo giusto in esito.json.
  4. Spostarli in `audio_comuni/ig_<nome>.m4a`, `python tempo.py analizza`, poi svuotare la cartella `_audio_nuovi`.
- Qualità audio (30/12/2026): sempre `suoni.volume()` + `suoni.CODIFICA` (192 kbps, volume fisso). Mai loudnorm in una passata.

## Caroselli di foto (dal 29/12/2026)
Un carosello in coda è una cartella di .jpg al posto del .mp4. Si aggiunge con:

    python piattaforma.py aggiungi-carosello <pagina> <cartella foto> <file caption.txt> [--dopo <id> | --dopo inizio]

Da 2 a 10 foto, in ordine di nome. Esce al turno in cui è il primo della coda, su Instagram e sulla Pagina Facebook collegata.
Le storie non sono gestite.

## Punteggio dei reel: pari età e commenti d'acquisto (dal 29/12/2026)
- `confronto.py`: ogni reel si confronta con quelli dello stesso prodotto a 24h, 72h e 7 giorni. Verdetti in `pagine/_statistiche/VERDETTI.md`
  (TIENI / CAMBIA UNA COSA / STOP), storico in `storico.json`. Quando si rifà un reel "CAMBIA", toccare SOLO la cosa indicata.
- "Vogliono comprare" = persone diverse che scrivono la parola chiave o chiedono prezzo/link/dove si compra.
- Validazione: RILANCIA = numeri da kill ma almeno 10 persone l'hanno chiesto (anche settimane fa) → nuovo angolo, non kill.
- Competitor dello scout in `scout.yaml`: ogni pagina attiva deve averne almeno uno leggibile.

## Basta clip riciclate (chiesto da Yasso il 31/12/2026)
- Lo stesso hook (prima clip del montaggio) esce al massimo 3 volte in tutto, su qualsiasi pagina. Cambiare solo testo o musica
  non fa un reel nuovo. Il corpo del video si può riusare.
- Dopo ogni `aggiungi` e prima del push: `python freschezza.py`. Se escono riciclati: `python freschezza.py applica <pagina>`
  (finiscono in `sospesi`, restano in coda ma non escono). Coda vuota è meglio di coda riciclata.
- Ogni hook nuovo parte da un reel già virale (analisi/), con un angolo diverso dagli ultimi usciti.
