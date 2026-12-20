"""Moteur de décision : 8 couches notées de -2 à +2, score sur 100, veto et gestion du risque.

Chaque couche renvoie un dict :
    {"score": float entre -2 et 2, ou None si indisponible,
     "detail": texte court pour le mode Expert,
     "phrase": raison en français courant (utilisée pour les 3 raisons du mode Simple)}
"""

from . import indicators as ind
from .calendrier import deblocages_proches, macro_proches

POIDS = {
    "technique": 30, "derives": 15, "flux": 15, "onchain": 10,
    "sentiment": 10, "macro": 10, "actualite": 5, "calendrier": 5,
}
NOMS = {
    "technique": "Technique et tendance", "derives": "Dérivés", "flux": "Flux (stablecoins)",
    "onchain": "On-chain (DeFi)", "sentiment": "Sentiment", "macro": "Macro",
    "actualite": "Actualité", "calendrier": "Calendrier",
}


def fr(x, d=1, signe=False):
    """Nombre au format français : 1 234,5"""
    return f"{x:{'+' if signe else ''},.{d}f}".replace(",", " ").replace(".", ",")


def borne(x, bas=-2.0, haut=2.0):
    return max(bas, min(haut, x))


def indispo(raison):
    return {"score": None, "detail": raison, "phrase": ""}


def _dernier(serie):
    return next((v for v in reversed(serie) if v is not None), None)


def _colonnes(bougies):
    return ([b[1] for b in bougies], [b[2] for b in bougies], [b[3] for b in bougies],
            [b[4] for b in bougies], [b[5] for b in bougies])


# --------------------------------------------------------------------------- 1. Technique
def couche_technique(bougies, court="4 h", moyen="12 h"):
    """bougies : {"4h": [...], "12h": [...], "1d": [...], "1w": [...]}.
    Pour la bourse, "4h" et "12h" reçoivent des bougies journalières et de 3 jours (étiquettes court/moyen)."""
    b4, b12, b1d, b1w = bougies.get("4h", []), bougies.get("12h", []), bougies.get("1d", []), bougies.get("1w", [])
    if len(b4) < 60 or len(b12) < 60 or len(b1d) < 60:
        return indispo("historique trop court"), {}, None

    o4, h4, l4, c4, v4 = _colonnes(b4)
    _, h12, l12, c12, _ = _colonnes(b12)
    _, _, _, c1d, _ = _colonnes(b1d)
    prix = c4[-1]
    brut, pos, neg, details = 0.0, [], [], []
    infos = {}

    # a) Tendance de fond : moyenne 200 semaines (repli : 200 jours)
    c1w = [b[4] for b in b1w]
    if len(c1w) >= 200:
        ref, nom_ref = ind.sma(c1w, 200)[-1], "moyenne 200 semaines"
    elif len(c1d) >= 200:
        ref, nom_ref = ind.sma(c1d, 200)[-1], "moyenne 200 jours"
    else:
        ref, nom_ref = None, None
    fond = None
    if ref:
        fond = "haussière" if prix > ref else "baissière"
        ecart = (prix / ref - 1) * 100
        brut += 1.5 if prix > ref else -1.5
        (pos if prix > ref else neg).append(f"le prix est {'au-dessus' if prix > ref else 'en dessous'} de sa {nom_ref} ({ecart:+.0f} %)")
        details.append(f"Fond : {fond} ({nom_ref} {fr(ref, 2) if ref >= 1 else f'{ref:.3g}'.replace('.', ',')})")
        infos["tendance_fond"] = fond

    # b) Journalier : EMA 50
    e50 = ind.ema(c1d, 50)[-1]
    if e50:
        brut += 1 if c1d[-1] > e50 else -1
        details.append(f"1 j : {'au-dessus' if c1d[-1] > e50 else 'sous'} l'EMA 50")

    # c) 12 h : EMA 9/21 filtrée par l'ADX
    e9, e21 = ind.ema(c12, 9)[-1], ind.ema(c12, 21)[-1]
    adx12, pdi, mdi = ind.adx(h12, l12, c12)
    a = _dernier(adx12)
    infos["adx_12h"] = round(a, 1) if a is not None else None
    if e9 and e21 and a is not None:
        if a < 20:
            details.append(f"12 h : pas de tendance nette (ADX {a:.0f})")
        else:
            haussier = e9 > e21
            brut += 1 if haussier else -1
            (pos if haussier else neg).append(
                f"tendance {'haussière' if haussier else 'baissière'} nette sur 12 h (ADX {a:.0f})")
            details.append(f"12 h : EMA 9 {'>' if haussier else '<'} EMA 21, ADX {a:.0f}")

    # d) 12 h : nuage Ichimoku
    sa, sb = ind.ichimoku_nuage(h12, l12)
    if sa and sb:
        haut_n, bas_n = max(sa, sb), min(sa, sb)
        if c12[-1] > haut_n:
            brut += 0.5
            details.append("12 h : au-dessus du nuage Ichimoku")
        elif c12[-1] < bas_n:
            brut -= 0.5
            details.append("12 h : sous le nuage Ichimoku")
        else:
            details.append("12 h : dans le nuage Ichimoku (neutre)")

    # e) 4 h : MACD
    _, _, hist = ind.macd(c4)
    h_der, h_prec = hist[-1], hist[-2]
    if h_der is not None and h_prec is not None:
        if h_der > 0 and h_der >= h_prec:
            brut += 1
            pos.append("l'élan à court terme accélère à la hausse (MACD 4 h)")
        elif h_der < 0 and h_der <= h_prec:
            brut -= 1
            neg.append("l'élan à court terme accélère à la baisse (MACD 4 h)")
        details.append(f"4 h : MACD {'positif' if h_der > 0 else 'négatif'}")

    # f) 4 h : RSI
    r = ind.rsi(c4)[-1]
    infos["rsi_4h"] = round(r, 1) if r is not None else None
    if r is not None:
        if r >= 75:
            brut -= 1
            neg.append(f"le prix est en surchauffe (RSI 4 h à {r:.0f})")
        elif r >= 55:
            brut += 0.5
        elif r <= 25:
            brut += 0.5 if fond == "haussière" else 0
            if fond == "haussière":
                pos.append(f"repli excessif dans une tendance de fond haussière (RSI 4 h à {r:.0f})")
        elif r <= 45:
            brut -= 0.5
        details.append(f"4 h : RSI {r:.0f}")

    # g) 4 h : volumes (OBV) et VWAP
    o_pente = ind.pente(ind.ema(ind.obv(c4, v4), 10), 12)
    p_pente = ind.pente(c4, 12)
    if o_pente is not None and p_pente is not None:
        if p_pente > 0 and o_pente > 0:
            brut += 0.5
            details.append("4 h : hausse soutenue par les volumes (OBV)")
        elif p_pente > 0 and o_pente < 0:
            brut -= 0.5
            neg.append("la hausse récente n'est pas suivie par les volumes")
        elif p_pente < 0 and o_pente < 0:
            brut -= 0.5
            details.append("4 h : baisse confirmée par les volumes (OBV)")
    vw = ind.vwap(h4, l4, c4, v4)[-1]
    if vw:
        details.append(f"4 h : prix {'au-dessus' if prix > vw else 'sous'} du VWAP")

    # h) Bollinger : compression
    _, bh, bb, larg = ind.bollinger(c4)
    largeurs = [x for x in larg if x is not None]
    if len(largeurs) > 100:
        seuil = sorted(largeurs[-120:])[12]  # 10 % les plus étroits
        infos["compression_bollinger"] = largeurs[-1] <= seuil
        if infos["compression_bollinger"]:
            details.append("4 h : compression des bandes de Bollinger (mouvement fort probable)")

    # i) Chandeliers (information, poids faible)
    fig = ind.chandeliers(o4, h4, l4, c4)
    if fig:
        brut += 0.25 * fig[1]
        details.append(f"4 h : figure « {fig[0]} »")
        infos["chandelier"] = fig[0]

    # j) Fibonacci (information)
    fib = ind.fibonacci(h4, l4, 90)
    proche = min(("38,2 %", "50 %", "61,8 %"), key=lambda k: abs(fib[k] - prix))
    if abs(fib[proche] - prix) / prix < 0.01:
        details.append(f"4 h : prix sur le retracement de Fibonacci {proche}")

    infos["atr_4h"] = _dernier(ind.atr(h4, l4, c4))
    infos["atr_12h"] = _dernier(ind.atr(h12, l12, c12))
    infos["atr_1d"] = _dernier(ind.atr([b[2] for b in b1d], [b[3] for b in b1d], c1d))
    score = borne(brut / 3)
    if (court, moyen) != ("4 h", "12 h"):
        ren = lambda t: t.replace("12 h", moyen).replace("4 h", court)
        details, pos, neg = [ren(x) for x in details], [ren(x) for x in pos], [ren(x) for x in neg]
    phrase_pos = pos[0] if pos else ""
    phrase_neg = neg[0] if neg else ""
    return ({"score": score, "detail": " · ".join(details), "phrase": phrase_pos if score >= 0 else phrase_neg,
             "pour": pos, "contre": neg}, infos, fond)


# --------------------------------------------------------------------------- 2. Dérivés
def couche_derives(fin):
    if not fin:
        return indispo("pas de contrat perpétuel suivi")
    f = fin["financement_annuel_pct"]
    if f > 30:
        s, p = -2, f"les acheteurs à crédit sont en surnombre (financement {f:.0f} %/an) : risque de chute brutale"
    elif f > 15:
        s, p = -1, f"le levier acheteur est élevé (financement {f:.0f} %/an)"
    elif f < -20:
        s, p = 2, f"les vendeurs à découvert paient cher (financement {f:.0f} %/an) : rebond brutal possible"
    elif f < -5:
        s, p = 1, f"les vendeurs à découvert dominent (financement {f:.0f} %/an), signal à contre-courant"
    else:
        s, p = 0, ""
    return {"score": s, "detail": f"Financement {fr(f, 1, True)} %/an · open interest {fr(fin['open_interest_usd'] / 1e6, 0)} M$ (Hyperliquid)",
            "phrase": p}


# --------------------------------------------------------------------------- 3. Flux
def couche_flux(stable):
    if not stable:
        return indispo("DefiLlama indisponible")
    v7 = stable["variation_7j_pct"]
    if v7 > 1:
        s = 2
    elif v7 > 0.3:
        s = 1
    elif v7 < -1:
        s = -2
    elif v7 < -0.3:
        s = -1
    else:
        s = 0
    sens = "entre dans" if v7 > 0 else "sort de"
    p = f"de l'argent {sens} la crypto via les stablecoins ({fr(v7, 1, True)} % en 7 jours)" if s else ""
    return {"score": s, "detail": f"Stablecoins : {fr(stable['total_usd'] / 1e9, 0)} Md$, {fr(v7, 2, True)} % sur 7 j, "
                                  f"{fr(stable['variation_30j_pct'], 2, True)} % sur 30 j", "phrase": p}


# --------------------------------------------------------------------------- 4. On-chain (DeFi)
def couche_onchain(tvl_30j, prix_30j, chaine, symbole=""):
    if symbole == "BTC":
        return indispo("on-chain du bitcoin : source payante nécessaire (CryptoQuant, Glassnode)")
    if not chaine:
        return indispo("pas de réseau DeFi propre à cette crypto")
    if tvl_30j is None or prix_30j is None:
        return indispo(f"données DeFi du réseau {chaine} indisponibles")
    net = tvl_30j - prix_30j
    if net > 10:
        s = 2
    elif net > 3:
        s = 1
    elif net < -10:
        s = -2
    elif net < -3:
        s = -1
    else:
        s = 0
    p = (f"les capitaux {'affluent sur' if net > 0 else 'quittent'} le réseau {chaine} "
         f"({fr(net, 0, True)} % sur 30 j, corrigé du prix)") if s else ""
    return {"score": s, "detail": f"TVL {chaine} {fr(tvl_30j, 1, True)} % sur 30 j, prix {fr(prix_30j, 1, True)} % : flux net {fr(net, 1, True)} %",
            "phrase": p}


# --------------------------------------------------------------------------- 5. Sentiment
def couche_sentiment(fg, technique_score):
    if not fg:
        return indispo("indice Fear & Greed indisponible")
    v = fg["valeur"]
    if v <= 15:
        s = 2
    elif v <= 30:
        s = 1
    elif v >= 85:
        s = -2
    elif v >= 70:
        s = -1
    else:
        s = 0
    # Les extrêmes ne valent qu'avec confirmation : peur extrême + technique très négative => prudence
    if s > 0 and technique_score is not None and technique_score <= -1:
        s = min(s, 0.5)
    p = ""
    if s >= 1:
        p = f"le marché est dans la peur (Fear & Greed {v}), ce qui précède souvent les rebonds"
    elif s <= -1:
        p = f"le marché est euphorique (Fear & Greed {v}), ce qui précède souvent les corrections"
    return {"score": s, "detail": f"Fear & Greed {v} ({fg['libelle']}), veille {fg['veille']}", "phrase": p}


# --------------------------------------------------------------------------- 6. Actualité
def couche_actualite(news):
    if news is None:
        return indispo("aucune source d'actualités joignable")
    if news.get("grave"):
        return {"score": -2, "detail": f"Alerte : {news['grave']}", "phrase": f"actualité grave : « {news['grave'][:90]} »",
                "grave": news["grave"]}
    p, n = news.get("positif", 0), news.get("negatif", 0)
    total = p + n
    s = 0
    if total >= 2:
        ratio = (p - n) / total
        s = 1 if ratio > 0.4 else -1 if ratio < -0.4 else 0
    titre = news["titres"][0] if news.get("titres") else "aucune actualité récente"
    phrase = "" if s == 0 else f"les titres récents sont plutôt {'positifs' if s > 0 else 'négatifs'} ({p} positifs, {n} négatifs)"
    return {"score": s, "detail": f"{len(news.get('titres', []))} titres · dernier : {titre}", "phrase": phrase}


# --------------------------------------------------------------------------- 7. Macro
def couche_macro(macro):
    if not macro:
        return indispo("clé FRED non configurée")
    d, n = macro["dollar_20j_pct"], macro["nasdaq_20j_pct"]
    s = 0
    s += -1 if d > 1.5 else 1 if d < -1.5 else 0
    s += 1 if n > 3 else -1 if n < -3 else 0
    if s > 0:
        p = "le contexte mondial favorise le risque (dollar en baisse ou Bourse américaine en hausse)"
    elif s < 0:
        p = "le contexte mondial pèse sur le risque (dollar en hausse ou Bourse américaine en baisse)"
    else:
        p = ""
    return {"score": borne(s), "detail": f"Dollar {fr(d, 1, True)} % et Nasdaq {fr(n, 1, True)} % sur 20 séances", "phrase": p}


# --------------------------------------------------------------------------- 8. Calendrier
def couche_calendrier(symbole, volume_eur, macro_evts, deblocages, maintenant, eur_usd=1.08):
    s, details, phrases, veto = 0, [], [], []
    proches12 = macro_proches(macro_evts, maintenant, 12)
    proches48 = macro_proches(macro_evts, maintenant, 48)
    if proches12:
        veto.append(f"{proches12[0]['titre']} dans moins de 12 h")
    if proches48:
        s -= 1
        e = proches48[0]
        details.append(f"{e['titre']} le {e['date']:%d/%m à %H:%M} UTC")
        phrases.append(f"une annonce importante approche ({e['titre']})")
    for d in deblocages_proches(deblocages, symbole, maintenant, 30):
        volume_usd = volume_eur * eur_usd
        gros = (d["valeur_usd"] and volume_usd and d["valeur_usd"] > volume_usd) or d["pct_offre"] >= 2
        s -= 2 if gros else 1
        details.append(f"Déblocage le {d['date']:%d/%m} : {fr(d['pct_offre'])} % de l'offre {d['note']}".strip())
        phrases.append(f"un déblocage de jetons arrive le {d['date']:%d/%m}, ce qui pèse souvent sur le prix")
        if gros:
            veto.append(f"gros déblocage de jetons le {d['date']:%d/%m}")
    return {"score": borne(s), "detail": " · ".join(details) or "aucun événement dans les 48 h ni déblocage sous 30 j",
            "phrase": phrases[0] if phrases else "", "veto": veto}


# --------------------------------------------------------------------------- Assemblage
def score_global(couches):
    dispo = {k: c for k, c in couches.items() if c.get("score") is not None}
    poids = sum(POIDS[k] for k in dispo)
    if not poids:
        return None, 0
    somme = sum(POIDS[k] * c["score"] / 2 for k, c in dispo.items())
    return round(50 + 50 * somme / poids), poids


def risque(prix, atr, frais_ordre_pct, spread_pct, capital, risque_pct):
    if not atr or not prix:
        return None
    stop = prix - 1.5 * atr
    objectif = prix + 2.25 * atr
    gain_pct = (objectif / prix - 1) * 100
    stop_pct = (1 - stop / prix) * 100
    cout_pct = 2 * frais_ordre_pct + spread_pct
    taille = min(capital, capital * risque_pct / 100 / (stop_pct / 100)) if stop_pct > 0 else 0
    return {
        "entree": prix, "stop": stop, "objectif": objectif, "gain_pct": round(gain_pct, 2),
        "stop_pct": round(stop_pct, 2), "cout_pct": round(cout_pct, 3), "seuil_pct": round(3 * cout_pct, 3),
        "taille_eur": round(taille, 2), "perte_max_eur": round(taille * stop_pct / 100, 2),
    }


def decider(actif, couches, fond, infos, params):
    """Renvoie verdict, score, raisons, veto et bloc risque pour un actif."""
    score, poids_dispo = score_global(couches)
    groupe = actif["groupe"]
    seuil_achat = params["seuil_achat"]
    if groupe == "petite" or fond == "baissière":
        seuil_achat = params["seuil_achat_prudent"]

    spread_pct = (actif["ask"] - actif["bid"]) / actif["prix"] * 100 if actif["bid"] and actif["ask"] else 0.1
    atr = infos.get("atr_12h") if params["horizon"] == "12h" else infos.get("atr_4h")
    r = risque(actif["prix"], atr, actif["frais_ordre_pct"], spread_pct, params["capital_eur"], params["risque_pct"])

    veto_donnees, veto_achat = [], []
    if couches["technique"]["score"] is None or poids_dispo < params.get("poids_min", 60):
        veto_donnees.append("données insuffisantes")
    if spread_pct > params["spread_max_pct"]:
        veto_achat.append(f"écart acheteur-vendeur trop large ({fr(spread_pct, 2)} %)")
    if r and r["gain_pct"] < r["seuil_pct"]:
        veto_achat.append(f"frais trop élevés : objectif {fr(r['gain_pct'], 2)} % pour un seuil de {fr(r['seuil_pct'], 2)} %")
    sc = scenarios(actif["prix"], score, infos, actif["frais_ordre_pct"], spread_pct).get(params["horizon"]) if score is not None else None
    if sc and sc["central_pct"] <= 0 and not any(v.startswith("frais trop") for v in veto_achat):
        veto_achat.append("gain probable inférieur aux frais sur " + HORIZONS[params["horizon"]][0])
    veto_achat += couches["calendrier"].get("veto", [])
    if couches["actualite"].get("grave"):
        veto_achat.append("actualité grave en cours")

    if score is None or veto_donnees:
        verdict = "ATTENDRE"
    elif score >= seuil_achat:
        verdict = "ATTENDRE" if veto_achat else "ACHETER"
    elif score <= params["seuil_vente"]:
        verdict = "VENDRE"
    else:
        verdict = "ATTENDRE"

    # Trois raisons : contributions les plus fortes dans le sens du verdict
    contrib = sorted(((POIDS[k] * c["score"], k, c) for k, c in couches.items()
                      if c.get("score") is not None and c.get("phrase")), key=lambda x: abs(x[0]), reverse=True)
    if verdict == "ACHETER":
        raisons = [c["phrase"] for v, k, c in contrib if v > 0]
    elif verdict == "VENDRE":
        raisons = [c["phrase"] for v, k, c in contrib if v < 0]
    else:
        raisons = [f"veto : {v}" for v in veto_donnees + veto_achat]
        if not raisons:
            raisons = [f"score {score}/100 : ni assez haut pour acheter ({seuil_achat}), ni assez bas pour vendre "
                       f"({params['seuil_vente']})"]
        raisons += [c["phrase"] for v, k, c in contrib]
    tech = couches["technique"]
    if len(raisons) < 3:
        raisons += (tech.get("pour", []) if verdict != "VENDRE" else []) + tech.get("contre", [])
    vues, uniques = set(), []
    for x in raisons:
        if x and x not in vues:
            vues.add(x)
            uniques.append(x[0].upper() + x[1:])
    opposee = None
    if contrib:
        signe = 1 if verdict == "ACHETER" else -1 if verdict == "VENDRE" else 0
        if signe:
            contre = [c for v, k, c in contrib if v * signe < 0]
            opposee = contre[0]["phrase"] if contre else None

    return {
        "score": score, "verdict": verdict, "seuil_achat": seuil_achat, "raisons": uniques[:3],
        "point_contraire": opposee[0].upper() + opposee[1:] if opposee else None,
        "veto": veto_donnees + veto_achat, "risque": r, "spread_pct": round(spread_pct, 3),
        "poids_disponible": poids_dispo,
    }


# --------------------------------------------------------------------------- Scénarios par durée et top 3
# Durée -> (libellé, minutes, source de l'ATR, facteur). Les durées courtes sont déduites de l'ATR 4 h
# par la règle de la racine du temps (volatilité ~ racine de la durée).
HORIZONS = {
    "5min": ("5 min", 5, "atr_4h", (5 / 240) ** 0.5),
    "1h": ("1 h", 60, "atr_4h", 0.5),
    "4h": ("4 h", 240, "atr_4h", 1.0),
    "12h": ("12 h", 720, "atr_12h", 1.0),
    "24h": ("1 jour", 1440, "atr_1d", 1.0),
    "3j": ("3 jours", 4320, "atr_1d", 3 ** 0.5),
    "1s": ("1 semaine", 10080, "atr_1d", 7 ** 0.5),
}
PART_TENDANCE = 0.3   # part du mouvement habituel que le score peut « orienter » (volontairement modeste)
SCORE_MIN_TEST = 60   # score minimal pour figurer dans le top 3


def scenarios(prix, score, infos, frais_ordre_pct, spread_pct):
    """Pour chaque durée : mouvement habituel, fourchette et scénario central, en % net de frais."""
    res = {}
    cout = 2 * frais_ordre_pct + spread_pct
    for h, (_, _, cle, facteur) in HORIZONS.items():
        atr = infos.get(cle)
        if not atr or not prix or score is None:
            continue
        mouv = atr / prix * 100 * facteur
        incl = (score - 50) / 50
        res[h] = {
            "mouvement_pct": round(mouv, 3), "cout_pct": round(cout, 3),
            "bas_pct": round(-mouv - cout, 3), "haut_pct": round(mouv - cout, 3),
            "central_pct": round(incl * PART_TENDANCE * mouv - cout, 3),
            "rentable": mouv >= 3 * cout,
        }
    return res


BLOQUANTS = ("données", "écart", "gros déblocage", "actualité", "Décision", "Inflation", "un indice")


def top3(resultats):
    """Par durée : « conseil » = jusqu'à 3 options qui passent la même règle que le signal ACHETER
    (score au seuil d'achat, gain probable positif après frais, aucun veto bloquant) ;
    « test » = les 3 meilleures prévisions, à lire même quand le bot ne conseille rien."""
    props = {}
    for h in HORIZONS:
        conseil, test = [], []
        for r in resultats:
            sc = (r.get("scenarios") or {}).get(h)
            if not sc or r["score"] is None or r["verdict"] == "VENDRE" or "données insuffisantes" in r["veto"]:
                continue
            fiche = {"symbole": r["symbole"], "nom": r.get("nom"), "marche": r["marche"], "prix": r["prix"],
                     "score": r["score"], "verdict": r["verdict"], "raisons": r["raisons"][:2], **sc}
            test.append(fiche)
            bloque = any(v.startswith(BLOQUANTS) or " dans moins de 12 h" in v for v in r["veto"])
            if r["score"] >= r["seuil_achat"] and sc["rentable"] and sc["central_pct"] > 0 and not bloque:
                conseil.append(fiche)
        conseil.sort(key=lambda f: f["central_pct"], reverse=True)
        test.sort(key=lambda f: (f["central_pct"], f["score"]), reverse=True)
        props[h] = {"conseil": conseil[:3], "test": conseil[:3] if conseil else test[:3]}
    return props


def plus_proches(resultats, n=3):
    """Les cryptos en ATTENDRE les plus proches d'un achat, avec ce qui leur manque."""
    res = []
    for r in resultats:
        if r["verdict"] != "ATTENDRE" or r["score"] is None or "données insuffisantes" in r["veto"]:
            continue
        manque = max(0, r["seuil_achat"] - r["score"])
        if r["score"] < 50:
            continue
        frein = r["veto"][0] if r["veto"] else None
        if not frein:
            negatifs = sorted(((c["score"] * c["poids"], c) for c in r["couches"].values()
                               if c["score"] is not None and c["score"] < 0), key=lambda x: x[0])
            frein = f"{negatifs[0][1]['nom'].lower()} défavorable" if negatifs else None
        res.append({"symbole": r["symbole"], "score": r["score"], "seuil": r["seuil_achat"], "manque": manque,
                    "frein": frein})
    res.sort(key=lambda x: (x["manque"], -x["score"]))
    return res[:n]
