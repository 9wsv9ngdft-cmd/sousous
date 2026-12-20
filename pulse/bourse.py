"""Bourse : actions, ETF, indices et or, analysés en journalier et en hebdomadaire.

Les prix viennent de Yahoo Finance (gratuit, souvent différé de 15 minutes, et figé quand la
Bourse est fermée). Les frais dépendent du courtier et de la mise : ils sont recalculés dans
l'appli ; ici on retient un ordre de référence (capital du config.json).
"""

from datetime import datetime, timedelta, timezone

from . import engine, sources
from . import indicators as ind
from .calendrier import charger as charger_calendrier
from .http import ErreurSource

# Durées utiles en bourse (séances), calculées à partir de l'ATR journalier
HORIZONS_BOURSE = {
    "24h": ("1 jour", 1440, 1.0),
    "3j": ("3 jours", 4320, 3 ** 0.5),
    "1s": ("1 semaine", 10080, 5 ** 0.5),  # 5 séances
    "1m": ("1 mois", 43200, 21 ** 0.5),    # ~21 séances
    "3m": ("3 mois", 129600, 63 ** 0.5),
    "6m": ("6 mois", 259200, 126 ** 0.5),
    "1a": ("1 an", 525600, 252 ** 0.5),
}
# Au-delà d'une semaine, le score (calculé sur le court terme) oriente moins l'estimation
PART_LONG = 0.15


def frais_courtier(cfg_bourse, mise_eur):
    """Coût d'un ordre en % de la mise (part fixe + part proportionnelle)."""
    c = cfg_bourse["courtiers"][cfg_bourse["courtier"]]
    return c["fixe_eur"] / mise_eur * 100 + c["pct"]


def scenarios_bourse(prix, score, atr_j, cout_pct):
    res = {}
    if not atr_j or not prix or score is None:
        return res
    for h, (_, minutes, facteur) in HORIZONS_BOURSE.items():
        mouv = atr_j / prix * 100 * facteur
        incl = (score - 50) / 50 * (1 if minutes <= 10080 else PART_LONG / engine.PART_TENDANCE)
        res[h] = {"mouvement_pct": round(mouv, 3), "cout_pct": round(cout_pct, 3),
                  "bas_pct": round(-mouv - cout_pct, 3), "haut_pct": round(mouv - cout_pct, 3),
                  "central_pct": round(incl * engine.PART_TENDANCE * mouv - cout_pct, 3),
                  "rentable": mouv >= 3 * cout_pct}
    return res


def couche_sentiment_vix(vix):
    if vix is None:
        return engine.indispo("VIX indisponible")
    if vix >= 35:
        s, p = 2, f"la peur est extrême à Wall Street (VIX {vix:.0f}), ce qui précède souvent les rebonds"
    elif vix >= 25:
        s, p = 1, f"les investisseurs sont inquiets (VIX {vix:.0f}), signal à contre-courant"
    elif vix <= 12:
        s, p = -1, f"les investisseurs sont très confiants (VIX {vix:.0f}), prudence"
    else:
        s, p = 0, ""
    return {"score": s, "detail": f"VIX (indice de la peur) à {vix:.1f}", "phrase": p}


def analyser(cfg, macro, maintenant, erreurs, log=print):
    cb = cfg["bourse"]
    params = {k: cfg[k] for k in ("seuil_achat", "seuil_achat_prudent", "seuil_vente", "capital_eur", "risque_pct")}
    # En bourse, seules technique, sentiment (VIX), macro, actualité et calendrier s'appliquent (60 points max)
    params.update({"horizon": "24h", "spread_max_pct": 0.5, "poids_min": 40})
    macro_evts, _ = charger_calendrier(sources_path(cfg))
    vix = None
    try:
        vb, _ = sources.yahoo_bougies("^VIX", "1d", "1mo")
        vix = vb[-1][4]
    except ErreurSource as e:
        erreurs.append(f"VIX : {e}")
    frais_pct = frais_courtier(cb, cfg["capital_eur"])
    res = []
    for t in cb["titres"]:
        log(f"- {t['nom']}")
        try:
            jour, meta = sources.yahoo_bougies(t["ticker"], "1d", "5y")
            sem, _ = sources.yahoo_bougies(t["ticker"], "1wk", "5y")
        except ErreurSource as e:
            erreurs.append(str(e))
            continue
        if len(jour) < 60:
            continue
        bougies = {"4h": jour, "12h": ind.agreger(jour, 3), "1d": jour, "1w": sem}
        tech, infos, fond = engine.couche_technique(bougies, court="1 j", moyen="3 j")
        infos["atr_4h"] = infos.get("atr_1d")  # le plan de trade se calcule sur 1 jour
        news = None
        if t["type"] == "action":  # les flux des ETF sont trop généraux pour être utiles
            try:
                news = sources.yahoo_actualites(t["ticker"], t["nom"])
            except ErreurSource:
                news = None
        couches = {k: engine.indispo("ne s'applique pas à la bourse") for k in engine.POIDS}
        couches["technique"] = tech
        couches["sentiment"] = couche_sentiment_vix(vix)
        couches["macro"] = engine.couche_macro(macro)
        couches["actualite"] = engine.couche_actualite(news) if news and news["titres"] else engine.indispo("pas d'actualité récente citant ce titre")
        couches["calendrier"] = engine.couche_calendrier(t["ticker"], 0, macro_evts, [], maintenant)
        prix = jour[-1][4]
        prec = jour[-2][4]
        actif = {"symbole": t["ticker"], "prix": prix, "bid": 0, "ask": 0, "groupe": "grande",
                 "frais_ordre_pct": frais_pct, "volume_eur": 0}
        d = engine.decider(actif, couches, fond, infos, {**params, "spread_max_pct": 9})
        if t["type"] == "indice":
            d["veto"] = d["veto"] + ["un indice ne s'achète pas directement : passe par un ETF qui le suit"]
            if d["verdict"] == "ACHETER":
                d["verdict"] = "ATTENDRE"
        derniere = datetime.fromtimestamp(jour[-1][0] / 1000, timezone.utc)
        res.append({
            "symbole": t["ticker"], "nom": t["nom"], "type": t["type"], "pea": t.get("pea", False),
            "devise": meta.get("currency", t.get("devise", "")), "marche": t["ticker"],
            "prix": prix, "variation_24h": round((prix / prec - 1) * 100, 2) if prec else None,
            "date_prix": derniere.isoformat(timespec="minutes"), "tendance_fond": fond, **d,
            "spread_pct": cb.get("spread_pct", 0.05),
            "scenarios": scenarios_bourse(prix, d["score"], infos.get("atr_1d"), 2 * frais_pct + cb.get("spread_pct", 0.05)),
            "couches": {k: {"nom": engine.NOMS[k], "poids": engine.POIDS[k],
                            "score": None if c["score"] is None else round(c["score"], 2), "detail": c["detail"]}
                        for k, c in couches.items() if c["score"] is not None or k in ("technique", "sentiment", "macro", "actualite", "calendrier")},
            "indicateurs": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in infos.items()},
            "bougies_4h": [[b[0], b[1], b[2], b[3], b[4]] for b in jour[-60:]],
        })
    ordre = {"ACHETER": 0, "VENDRE": 1, "ATTENDRE": 2}
    res.sort(key=lambda r: (ordre[r["verdict"]], -(r["score"] or 0)))
    return res, vix


def sources_path(cfg):
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / "evenements.json"
