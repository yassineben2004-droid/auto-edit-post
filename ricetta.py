"""Ricetta — dal report di un reel virale a una BOZZA di ricette per una pagina.

Fase 2→3 della "Macchina": prende l'analisi di un reel (analisi/<id>/report.md, scritta dal
workflow "Analizza reel") e sforna uno scheletro di ricetta già pronto per ricette.yaml della
pagina: stessa struttura del virale (numero scene + ritmo dei tagli), clip della pagina già
infilate a rotazione, slot testo/cta da riempire. L'hook NON lo inventa il codice: lo scrive
il "cervello" (Claude) seguendo le regole, usando come spunto la caption/testo del virale.

Uso:
    python ricetta.py <pagina> <reel_id> [reel_id ...]
Esempio:
    python ricetta.py ciabattepazze DemuZChuX50 7268720844577262894

Stampa a schermo i blocchi YAML da incollare in pagine/<pagina>/ricette.yaml.
Non scrive nel repo e non tocca i workflow.

Regole promemoria (le applica chi riempie l'hook):
  - testo/cta NUOVI, mai copia del virale (leva: nuovo angolo)
  - MAI frasi su tempi di ordine/consegna ("arrivate oggi", "consegna lampo", ...)
  - caption a parte: "Link in Bio o Commenta <PAROLA> ..."
"""
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
POS_DEFAULT = 0.58          # altezza testo di default (gambe/pavimento); si aggiusta a mano
DUR_MAX = 3.0               # le clip originali durano ~3s: non superare
CTA_SECONDI = 3.0

# frasi vietate: se per sbaglio finiscono in uno spunto, il codice le segnala
VIETATE = ["arriv", "consegn", "spedi", "ordinat", "24h", "24 h", "entro natale", "entro il"]


def leggi_report(reel_id):
    p = BASE / "analisi" / reel_id / "report.md"
    if not p.exists():
        return None
    t = p.read_text(encoding="utf-8")
    d = {"id": reel_id, "durata": 0.0, "scene": 0, "caption": "", "scene_dur": []}
    m = re.search(r"durata:\s*([\d.]+)s\s*·\s*scene:\s*(\d+)", t)
    if m:
        d["durata"] = float(m.group(1))
        d["scene"] = int(m.group(2))
    m = re.search(r"drop audio[^:]*:\s*([\d.]+)s", t)
    d["drop"] = float(m.group(1)) if m else None
    m = re.search(r"##\s*Caption\s*\n(.+?)(?:\n##|\Z)", t, re.S)
    if m:
        d["caption"] = " ".join(m.group(1).split()).strip()
    # durate reali delle scene dalla tabella | # | da | a | testo |
    for da, a in re.findall(r"\|\s*\d+\s*\|\s*([\d.]+)s\s*\|\s*([\d.]+)s\s*\|", t):
        d["scene_dur"].append(round(min(float(a) - float(da), DUR_MAX), 2))
    if not d["scene_dur"] and d["scene"]:
        passo = round(min(d["durata"] / d["scene"], DUR_MAX), 2) if d["scene"] else DUR_MAX
        d["scene_dur"] = [passo] * d["scene"]
    return d


def clip_pagina(pagina):
    cart = BASE / "clip_originali" / pagina
    if not cart.exists():
        return []
    return sorted(p.stem for p in cart.glob("*.mp4"))


def avviso_vietate(testo):
    b = testo.lower()
    return [v for v in VIETATE if v in b]


def bozza(pagina, rep, clip, n):
    scene = rep["scene_dur"] or [DUR_MAX]
    nome = f"{pagina[:2]}_{rep['id'][-6:].lower()}_{n:02d}"
    pezzi = []
    for i, dur in enumerate(scene):
        c = clip[i % len(clip)] if clip else "NOME_CLIP"
        # standard: a tempo di musica, quindi dopo l'hook conta solo l'inizio (la fine la danno le battute)
        pezzi.append(f"      - {c} 0 {dur if i == 0 else 0}")
    spunto = rep["caption"] or "(nessuna caption nel report)"
    note = avviso_vietate(spunto)
    out = []
    out.append(f"  - nome: {nome}")
    out.append(f"    # spunto virale ({rep['id']}): {spunto[:140]}")
    if note:
        out.append(f"    # ATTENZIONE: lo spunto contiene parole vietate {note} — non riusarle")
    out.append(f"    # struttura: {len(scene)} scene, ritmo {scene} s" +
               (f", drop ~{rep['drop']}s" if rep.get("drop") else ""))
    out.append('    testo: "TODO hook nuovo (angolo diverso dallo spunto) 😏"')
    out.append(f"    posizione: {POS_DEFAULT}")
    out.append('    cta: "TODO punchline finale 😂"')
    out.append(f"    cta_posizione: {POS_DEFAULT}")
    out.append("    fps: 60")
    if len(scene) > 1:
        out.append(f'    audio: "TODO.m4a"      # python suoni.py scegli {pagina} → brano poco usato')
        out.append("    a_tempo: true")
        out.append(f"    battute: {[max(1, round(x * 2)) for x in scene[1:]]}   # a ~120 bpm; adattale alla canzone")
    out.append("    pezzi:")
    out += pezzi
    return "\n".join(out)


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    pagina = sys.argv[1]
    ids = sys.argv[2:]
    clip = clip_pagina(pagina)
    if not clip:
        print(f"# nota: nessuna clip trovata in clip_originali/{pagina}/ — i pezzi usano NOME_CLIP")
    print(f"# bozze per pagina '{pagina}' — incolla sotto 'reel:' in pagine/{pagina}/ricette.yaml")
    print(f"# clip disponibili: {', '.join(clip) if clip else '(nessuna)'}\n")
    n = 1
    for rid in ids:
        rep = leggi_report(rid)
        if not rep:
            print(f"# {rid}: manca analisi/{rid}/report.md — lancia prima il workflow 'Analizza reel'\n")
            continue
        print(bozza(pagina, rep, clip, n))
        print()
        n += 1


if __name__ == "__main__":
    main()
