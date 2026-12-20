#!/usr/bin/env python3
"""Pulse 2027 : scan des cryptos et écriture de docs/data/signals.json.

Usage :
    python run.py                 scan réel (Bitvavo, secours Kraken)
    python run.py --demo          données simulées, pour tester sans Internet
    python run.py --top 15        limiter le nombre de cryptos analysées
    python run.py --horizon 12h   calculer stop et objectif sur 12 h

Aucun ordre n'est jamais passé : l'outil analyse et alerte seulement.
"""

import argparse
import json
import math
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pulse import __version__, bourse, calendrier, engine, previsions, sources
from pulse.http import ErreurSource

RACINE = Path(__file__).resolve().parent
AVERTISSEMENT = ("Outil d'aide à la décision : analyses techniques et indicateurs, pas un conseil en investissement. "
                 "Aucun gain n'est garanti. Le bot ne passe aucun ordre.")


def charger_config():
    cfg = json.loads((RACINE / "config.json").read_text(encoding="utf-8"))
    # Les clés peuvent aussi venir de variables d'environnement (secrets GitHub)
    for cle, env in (("cryptopanic", "CRYPTOPANIC_KEY"), ("fred", "FRED_KEY"),
                     ("telegram_jeton", "TELEGRAM_BOT_TOKEN"), ("telegram_chat", "TELEGRAM_CHAT_ID")):
        if os.environ.get(env):
            cfg["cles"][cle] = os.environ[env]
    return cfg


def log(msg):
    print(msg, flush=True)


def essayer(nom, fonction, *args, erreurs=None):
    try:
        return fonction(*args)
    except (ErreurSource, KeyError, ValueError, TypeError, IndexError, StopIteration) as e:
        log(f"  ! {nom} indisponible : {e}")
        if erreurs is not None:
            erreurs.append(f"{nom} : indisponible")
        return None


def frais_ordre(cfg, actif):
    plateforme = cfg["plateforme"]
    frais = cfg["frais_pct"]
    if plateforme == "bitvavo":
        if actif.get("paire_usdc"):
            return frais["bitvavo_usdc"], "Bitvavo, paire USDC"
        return frais["bitvavo_eur_taker"], "Bitvavo, paire EUR"
    return frais.get(plateforme, frais["bitvavo_eur_taker"]), plateforme.capitalize()


def choisir_univers(liste, cfg):
    liste = [a for a in liste if a["volume_eur"] >= cfg["volume_min_eur"]]
    liste.sort(key=lambda a: a["volume_eur"], reverse=True)
    liste = liste[:cfg["top"]]
    for rang, a in enumerate(liste, 1):
        a["rang_volume"] = rang
        a["groupe"] = "majeure" if a["symbole"] in ("BTC", "ETH") else "grande" if rang <= 15 else "petite"
    return liste


def analyser(cfg, src, univers, marche, maintenant, params, demo_bougies=None):
    macro_evts, deblocages = calendrier.charger(RACINE / "evenements.json")
    actualites = marche.get("actualites")
    resultats = []
    for a in univers:
        log(f"- {a['symbole']}")
        bougies = demo_bougies[a["symbole"]] if demo_bougies else essayer(
            f"bougies {a['symbole']}", src.bougies_par_horizon, a["marche"])
        if not bougies:
            continue
        a["frais_ordre_pct"], a["paire_frais"] = frais_ordre(cfg, a)
        tech, infos, fond = engine.couche_technique(bougies)
        c1d = [b[4] for b in bougies["1d"]]
        prix_30j = (c1d[-1] / c1d[-31] - 1) * 100 if len(c1d) > 31 else None
        chaine = sources.CHAINES.get(a["symbole"])
        tvl = marche.get("tvl", {}).get(a["symbole"])
        couches = {
            "technique": tech,
            "derives": engine.couche_derives((marche.get("derives") or {}).get(a["symbole"])) if marche.get("derives") is not None
            else engine.indispo("Hyperliquid indisponible"),
            "flux": engine.couche_flux(marche.get("stablecoins")),
            "onchain": engine.couche_onchain(tvl, prix_30j, chaine, a["symbole"]),
            "sentiment": engine.couche_sentiment(marche.get("fear_greed"), tech.get("score")),
            "macro": engine.couche_macro(marche.get("macro")),
            "actualite": engine.couche_actualite(actualites.get(a["symbole"]) if actualites is not None else None),
            "calendrier": engine.couche_calendrier(a["symbole"], a["volume_eur"], macro_evts, deblocages, maintenant),
        }
        d = engine.decider(a, couches, fond, infos, params)
        d["scenarios"] = engine.scenarios(a["prix"], d["score"], infos, a["frais_ordre_pct"], d["spread_pct"])
        b4 = bougies["4h"][-60:]
        resultats.append({
            "symbole": a["symbole"], "nom": a.get("nom", ""), "marche": a["marche"], "groupe": a["groupe"], "rang_volume": a["rang_volume"],
            "prix": a["prix"], "variation_24h": round(a["variation_24h"], 2) if a.get("variation_24h") is not None else None,
            "volume_eur": round(a["volume_eur"]), "paire_frais": a["paire_frais"], "frais_ordre_pct": a["frais_ordre_pct"],
            "tendance_fond": fond, **d,
            "couches": {k: {"nom": engine.NOMS[k], "poids": engine.POIDS[k],
                            "score": None if c["score"] is None else round(c["score"], 2), "detail": c["detail"]}
                        for k, c in couches.items()},
            "indicateurs": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in infos.items()},
            "bougies_4h": [[b[0], b[1], b[2], b[3], b[4]] for b in b4],
        })
    ordre = {"ACHETER": 0, "VENDRE": 1, "ATTENDRE": 2}
    resultats.sort(key=lambda r: (ordre[r["verdict"]], -(r["score"] or 0)))
    return resultats, macro_evts


def donnees_marche(cfg, univers, erreurs):
    log("Données de marché…")
    marche = {
        "fear_greed": essayer("Fear & Greed", sources.fear_greed, erreurs=erreurs),
        "stablecoins": essayer("Stablecoins DefiLlama", sources.stablecoins_defillama, erreurs=erreurs),
        "derives": essayer("Dérivés Hyperliquid", sources.financements_hyperliquid, erreurs=erreurs),
        "macro": essayer("Macro FRED", sources.macro_fred, cfg["cles"]["fred"], erreurs=erreurs) if cfg["cles"]["fred"] else None,
        "actualites": None, "tvl": {},
    }
    rss = essayer("Actualités (flux RSS)", sources.actualites_rss, univers, sources.FLUX_CRYPTO, erreurs=erreurs)
    if rss:
        marche["actualites"], marche["nb_titres"] = rss
    if cfg["cles"]["cryptopanic"]:
        cp = essayer("Actualités CryptoPanic", sources.actualites_cryptopanic,
                     cfg["cles"]["cryptopanic"], [a["symbole"] for a in univers], erreurs=erreurs)
        marche["actualites"] = sources.fusionner_actualites(marche["actualites"], cp)
    for a in univers:
        chaine = sources.CHAINES.get(a["symbole"])
        if chaine:
            marche["tvl"][a["symbole"]] = essayer(f"TVL {chaine}", sources.tvl_chaine, chaine)
    return marche


# --------------------------------------------------------------------------- Mode démo
def bougies_simulees(prix, graine, derive):
    rnd = random.Random(graine)

    def serie(n, pas_ms, vol):
        p, res, t0 = prix, [], int(time.time() * 1000) - n * pas_ms
        chemin = []
        for _ in range(n):
            p *= math.exp(rnd.gauss(derive * vol / 3, vol))
            chemin.append(p)
        echelle = prix / chemin[-1]
        prec = chemin[0] * echelle
        for i, c in enumerate(chemin):
            c *= echelle
            o = prec
            h, l = max(o, c) * (1 + abs(rnd.gauss(0, vol / 3))), min(o, c) * (1 - abs(rnd.gauss(0, vol / 3)))
            res.append((t0 + i * pas_ms, o, h, l, c, rnd.uniform(500, 1500) * (1 + 3 * abs(c - o) / o)))
            prec = c
        return res

    h = 3600 * 1000
    return {"4h": serie(500, 4 * h, 0.012), "12h": serie(300, 12 * h, 0.02), "1d": serie(1440, 24 * h, 0.035),
            "1w": serie(220, 168 * h, 0.03)}


def scan_demo(cfg, params):
    maintenant = sources.maintenant()
    base = [("BTC", 43800, 0.2), ("ETH", 1450, 0.6), ("SOL", 62, 1.0), ("XRP", 0.82, -0.8), ("ADA", 0.21, -1.2),
            ("DOGE", 0.061, 0.0), ("LINK", 6.9, 1.4), ("AVAX", 7.4, -0.4)]
    univers, simu = [], {}
    for i, (s, p, der) in enumerate(base):
        univers.append({"symbole": s, "marche": f"{s}-EUR", "prix": p, "volume_eur": 5e7 / (i + 1), "bid": p * 0.9997,
                        "ask": p * 1.0003, "variation_24h": der * 1.5, "paire_usdc": s in ("BTC", "ETH", "SOL")})
        simu[s] = bougies_simulees(p, i + 7, der)
    univers = choisir_univers(univers, {**cfg, "volume_min_eur": 0})
    marche = {
        "fear_greed": {"valeur": 18, "libelle": "Extreme Fear", "veille": 21},
        "stablecoins": {"total_usd": 3.1e11, "variation_7j_pct": 0.45, "variation_30j_pct": 1.2},
        "derives": {"BTC": {"financement_annuel_pct": -6.5, "open_interest_usd": 9.1e9, "premium_pct": -0.01},
                    "ETH": {"financement_annuel_pct": 4.0, "open_interest_usd": 3.2e9, "premium_pct": 0},
                    "SOL": {"financement_annuel_pct": 22.0, "open_interest_usd": 1.1e9, "premium_pct": 0.02},
                    "XRP": {"financement_annuel_pct": 35.0, "open_interest_usd": 6e8, "premium_pct": 0.03}},
        "macro": None, "actualites": None, "tvl": {"ETH": 4.0, "SOL": 9.0, "AVAX": -12.0, "ADA": -2.0},
    }
    res, macro_evts = analyser(cfg, None, univers, marche, maintenant, params, demo_bougies=simu)
    return res, marche, macro_evts, "Démo (données simulées)", ["Mode démo : prix et indicateurs simulés"], \
        {a["symbole"]: a["prix"] for a in univers}


def journal_demo(propositions, maintenant):
    """Journal fictif pour montrer l'onglet Résultats avant le premier vrai scan."""
    rnd = random.Random(3)
    j = {"en_cours": [], "terminees": [], "bilan": {}}
    for i in range(40):
        h = previsions.DUREES_BOT[i % 4]
        fin = maintenant - timedelta(minutes=37 * i + 20)
        mouv = {"1h": 0.6, "4h": 1.3, "12h": 2.4, "24h": 3.5}[h]
        central, cout = round(rnd.uniform(0.05, 0.3) * mouv, 3), 0.15
        reel = round(rnd.gauss(central * 0.4, mouv * 0.8), 3)
        s = rnd.choice(["BTC", "ETH", "SOL", "LINK"])
        j["terminees"].append({
            "id": f"demo{i}", "horizon": h, "symbole": s, "debut": (fin - timedelta(minutes=engine.HORIZONS[h][1])).isoformat(timespec="seconds"),
            "echeance": fin.isoformat(timespec="seconds"), "fin": fin.isoformat(timespec="seconds"), "mise_eur": 10.0,
            "prix_entree": 100.0, "prix_sortie": round(100 * (1 + (reel + cout) / 100), 4), "score": rnd.randint(60, 85),
            "central_pct": central, "bas_pct": -mouv - cout, "haut_pct": mouv - cout, "cout_pct": cout,
            "prevu_eur": round(central / 10, 3), "resultat": "terminé", "reel_pct": reel, "reel_eur": round(reel / 10, 3),
            "bon_sens": (reel > 0) == (central > 0), "dans_fourchette": -mouv - cout <= reel <= mouv - cout,
            "conseille": i % 3 != 0})
    return previsions.mettre_a_jour(j, propositions, {}, maintenant)


def bourse_a_rafraichir(chemin, maintenant):
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"))
        if d.get("demo"):
            return True
        return (maintenant - datetime.fromisoformat(d["genere_le"])) > timedelta(minutes=55)
    except (OSError, json.JSONDecodeError, KeyError, ValueError):
        return True


def simuler_yahoo():
    """Mode démo : remplace Yahoo Finance par des séries simulées."""
    graines = {}

    def fausses_bougies(ticker, intervalle="1d", periode="5y"):
        g = graines.setdefault(ticker, len(graines) + 30)
        b = bougies_simulees(100 + g * 7, g, (g % 5 - 2) * 0.4)
        return (b["1d"][-1200:] if intervalle == "1d" else b["1w"]), {"currency": "EUR" if "." in ticker else "USD"}

    sources.yahoo_bougies = fausses_bougies
    sources.yahoo_actualites = lambda t, n="": {"titres": [], "positif": 0, "negatif": 0, "grave": None}


# --------------------------------------------------------------------------- Programme principal
def main():
    ap = argparse.ArgumentParser(description="Pulse 2027, scan crypto")
    ap.add_argument("--demo", action="store_true", help="données simulées")
    ap.add_argument("--top", type=int, help="nombre maximal de cryptos")
    ap.add_argument("--horizon", choices=("4h", "12h"))
    ap.add_argument("--sortie", default=str(RACINE / "docs" / "data" / "signals.json"))
    ap.add_argument("--sans-telegram", action="store_true")
    ap.add_argument("--bourse", action="store_true", help="forcer l'analyse bourse")
    args = ap.parse_args()

    cfg = charger_config()
    if args.top:
        cfg["top"] = args.top
    if args.horizon:
        cfg["horizon"] = args.horizon
    params = {k: cfg[k] for k in ("seuil_achat", "seuil_achat_prudent", "seuil_vente", "spread_max_pct",
                                  "capital_eur", "risque_pct", "horizon")}
    debut = time.time()
    erreurs = []

    if args.demo:
        resultats, marche, macro_evts, nom_source, erreurs, prix_actuels = scan_demo(cfg, params)
    else:
        src, liste = None, None
        for classe in (sources.Bitvavo, sources.Kraken):
            log(f"Source de prix : {classe.nom}…")
            s = classe()
            liste = essayer(classe.nom, s.univers, erreurs=erreurs)
            if liste:
                src = s
                break
        if not src:
            log("Aucune source de prix joignable. Vérifie ta connexion.")
            sys.exit(1)
        univers = choisir_univers(liste, cfg)
        log(f"{len(univers)} cryptos retenues sur {len(liste)} listées.")
        marche = donnees_marche(cfg, univers, erreurs)
        maintenant = sources.maintenant()
        resultats, macro_evts = analyser(cfg, src, univers, marche, maintenant, params)
        nom_source = src.nom
        prix_actuels = {a["symbole"]: a["prix"] for a in liste}

    maintenant = sources.maintenant()
    propositions = engine.top3(resultats)
    chemin_journal = Path(args.sortie).with_name("previsions.json")
    if args.demo:
        journal = journal_demo(propositions, maintenant)
    else:
        journal = previsions.mettre_a_jour(previsions.charger(chemin_journal), propositions, prix_actuels, maintenant)
    # ---- Bourse (actions, ETF) : une fois par heure suffit, la Bourse bouge moins et ferme la nuit
    chemin_bourse = Path(args.sortie).with_name("bourse.json")
    if cfg.get("bourse", {}).get("actif") and (args.demo or args.bourse or bourse_a_rafraichir(chemin_bourse, maintenant)):
        log("\nBourse…")
        err_b = []
        if args.demo:
            simuler_yahoo()
        try:
            res_b, vix = bourse.analyser(cfg, marche.get("macro"), maintenant, err_b, log=log)
        except Exception as e:  # noqa: BLE001 - la bourse ne doit jamais bloquer le scan crypto
            log(f"  ! Bourse indisponible : {e}")
            res_b, vix = [], None
            err_b.append(f"Bourse : {e}")
        if res_b:
            props_b = engine.top3(res_b)
            journal["bourse"] = previsions.mettre_a_jour(
                journal.get("bourse") or {"en_cours": [], "terminees": [], "bilan": {}}, props_b,
                {x["symbole"]: x["prix"] for x in res_b}, maintenant, durees=previsions.DUREES_BOURSE,
                ouvrir=maintenant.weekday() < 5)
        cb = cfg["bourse"]
        chemin_bourse.write_text(json.dumps({
            "version": __version__, "genere_le": maintenant.isoformat(timespec="seconds"), "demo": bool(args.demo),
            "source_prix": "Yahoo Finance (souvent différé de 15 min)", "vix": vix,
            "courtier": cb["courtier"], "courtiers": cb["courtiers"], "spread_pct": cb.get("spread_pct", 0.05),
            "part_tendance": engine.PART_TENDANCE, "erreurs": err_b[:10], "actifs": res_b,
            "avertissement": AVERTISSEMENT}, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"{len(res_b)} titres de bourse analysés -> {chemin_bourse}")
    previsions.enregistrer(journal, chemin_journal)
    prochains = [{"date": e["date"].isoformat(), "titre": e["titre"]}
                 for e in sorted(macro_evts, key=lambda e: e["date"]) if e["date"] >= maintenant][:3]
    sortie = {
        "version": __version__, "genere_le": maintenant.isoformat(timespec="seconds"),
        "duree_s": round(time.time() - debut, 1), "source_prix": nom_source, "plateforme": cfg["plateforme"],
        "horizon": cfg["horizon"], "demo": bool(args.demo),
        "marche": {
            "fear_greed": marche.get("fear_greed"), "stablecoins": marche.get("stablecoins"), "macro": marche.get("macro"),
            "prochains_evenements": prochains,
        },
        "seuils": {"achat": cfg["seuil_achat"], "achat_prudent": cfg["seuil_achat_prudent"], "vente": cfg["seuil_vente"]},
        "erreurs": erreurs, "propositions": propositions, "plus_proches": engine.plus_proches(resultats),
        "nb_titres_actualites": marche.get("nb_titres"),
        "durees": {h: v[0] for h, v in engine.HORIZONS.items()},
        "actifs": resultats, "avertissement": AVERTISSEMENT,
    }

    chemin = Path(args.sortie)
    precedents = {}
    if chemin.exists():
        try:
            precedents = {a["symbole"]: a["verdict"] for a in json.loads(chemin.read_text(encoding="utf-8"))["actifs"]}
        except (json.JSONDecodeError, KeyError):
            pass
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"\n{len(resultats)} cryptos analysées en {sortie['duree_s']} s -> {chemin}")
    for r in resultats[:10]:
        log(f"  {r['symbole']:<6} {r['verdict']:<9} {r['score'] if r['score'] is not None else '—':>3}/100")

    # Alertes Telegram : seulement les nouveaux ACHETER / VENDRE
    cles = cfg["cles"]
    if not args.sans_telegram and not args.demo and cles["telegram_jeton"] and cles["telegram_chat"]:
        nouveaux = [r for r in resultats if r["verdict"] in ("ACHETER", "VENDRE") and precedents.get(r["symbole"]) != r["verdict"]]
        for r in nouveaux:
            rq = r["risque"] or {}
            texte = (f"Pulse 2027 · {r['symbole']} : {r['verdict']} ({r['score']}/100)\n"
                     + "\n".join(f"• {x}" for x in r["raisons"])
                     + (f"\nEntrée {rq['entree']:.4g} · stop {rq['stop']:.4g} · objectif {rq['objectif']:.4g}" if rq else "")
                     + "\nPas un conseil en investissement.")
            essayer("Telegram", sources.envoyer_telegram, cles["telegram_jeton"], cles["telegram_chat"], texte)


if __name__ == "__main__":
    main()
