"""Agente TREND (Google Trends) — cosa cerca la gente in Italia ADESSO, con trendspyg.

pytrends è morto (archiviato apr 2025): trendspyg (MIT, mantenuto) è l'alternativa.

Due usi:
- trending_now(geo): le ricerche di tendenza di adesso dal feed RSS di Google Trends.
  È HTTP puro (veloce, 5 min di cache, regge bene anche da GitHub Actions): lo chiama il
  radar a ogni giro e lo mette nel report, così il Trend non dipende più solo dagli hashtag
  TikTok (che TikTok blocca da gratis).
- interesse(keyword, geo): l'indice 0-100 nel tempo + crescita %, per capire se un prodotto
  è in salita. On-demand (gira su browser headless → può beccare 429), quindi fail-soft:
  lo chiama il "cervello" sulla scheda di un prodotto, NON il radar a ogni giro.

A mano:  python -c "import trend_google as T; print(T.trending_now())"
"""


def trending_now(geo="IT", n=20):
    """Ricerche di tendenza adesso in <geo>. Lista di {keyword, traffico}. Solleva se non raggiungibile."""
    from trendspyg import download_google_trends_rss
    env = download_google_trends_rss(geo=geo, output_format="dict", normalize=True,
                                     include_articles=False, include_images=False, cache=True)
    trends = env.get("trends") if isinstance(env, dict) else (env or [])
    out = []
    for t in (trends or [])[:n]:
        kw = t.get("keyword") or t.get("query") or t.get("title") or t.get("trend") or ""
        if not kw:
            continue
        out.append({"keyword": str(kw).strip()[:80],
                    "traffico": t.get("traffic") or t.get("approx_traffic") or t.get("volume")})
    return out


def _crescita(serie):
    vals = [v for v in serie if isinstance(v, (int, float))]
    if len(vals) < 4:
        return None
    testa = sum(vals[:3]) / 3
    coda = sum(vals[-3:]) / 3
    return round((coda - testa) / max(testa, 1) * 100)


def interesse(keyword, geo="IT", timeframe="today 3-m"):
    """Interesse 0-100 nel tempo per una keyword + crescita %. On-demand, può fallire (browser/429)."""
    from trendspyg import download_google_trends_interest_over_time
    rows = download_google_trends_interest_over_time(keyword, geo=geo, timeframe=timeframe, output_format="dict")
    serie = []
    for r in (rows or []):
        v = r.get("value")
        if isinstance(v, list):
            v = v[0] if v else None
        if isinstance(v, (int, float)):
            serie.append(v)
    return {"keyword": keyword, "geo": geo, "timeframe": timeframe,
            "ora": serie[-1] if serie else None, "picco": max(serie) if serie else None,
            "crescita_pct": _crescita(serie), "punti": len(serie)}
