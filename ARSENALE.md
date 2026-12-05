# Arsenale dell'Ufficio Dropshipping AI (5/12/2026)

Strumenti open source / gratuiti scelti per gli agenti. ✅ = già dentro il sistema · 🔜 = prossimo · ⛔ = scartato e perché.

## Ricerca prodotto
| Strumento | Cosa dà | Stato |
|---|---|---|
| Meta Ad Library API ufficiale (`ads_archive`) | tutti gli annunci consegnati nell'UE, quindi gli store che fanno ads in Italia adesso: da quanti giorni sono attivi, quanti annunci, copertura UE | ✅ `ricerca.py` + `ricerca.yaml` |
| yt-dlp | video recenti dei profili TikTok competitor con le views, senza login | ✅ `scout.py` |
| Instagram business discovery (API Meta) | post dei competitor IG | ✅ in `scout.py`, ma bloccato dal permesso (errore #10) |
| Scraper "senza API" della Ad Library (meta-ads-collector e simili) | stesse info via API interne di Meta | ⛔ violano i termini di Meta, rischio sui tuoi account |
| Scraper TikTok Shop (Apify) | vendite stimate | ⛔ a pagamento; TikTok Shop non è il tuo canale in Italia |

## Video in codice (0 crediti)
| Strumento | Licenza | Stato |
|---|---|---|
| Motore v2 (HTML + canvas + Playwright + ffmpeg) | nostro | ✅ `reel_codice/v2/`: clip vere, tagli a tempo, zoom-punch/whip/drop, color grade, grana, testo parola per parola, cartello finale |
| three.js | MIT | ✅ mascotte 3D (`reel_codice/`) |
| RobotExpressive (Tomás Laulhé / Quaternius) | CC0 | 🔜 personaggio con 14 animazioni vere (ballo, saluto, sì/no, salto) per i reel mascotte |
| KayKit / Quaternius animation library | CC0 | 🔜 personaggi umani animati (si scaricano da itch.io, da fare a mano una volta) |
| HyperFrames (HeyGen) | Apache-2.0 | 🔜 stesso principio del motore v2 (HTML → video); da valutare per i template già pronti |
| Remotion | gratis per persone singole | alternativa in React; non serve finché basta il motore v2 |

## Regole che valgono per tutti gli agenti
- Metodo Mani + TTPAnt (skill `metodo-dropshipping-organico`): scheda prodotto, 2-2-2, kill a 15 video senza outlier.
- Mai: recensioni finte, countdown finti, prezzi barrati gonfiati, claim salute, repost di video altrui, frasi su tempi di ordine/consegna.
- Crediti Higgsfield e soldi: sempre proposta all'Ufficio, mai in automatico.
