"""Journal des prévisions du bot : il « achète » en test sa meilleure option pour chaque durée,
avec une mise fictive, puis compare à l'échéance le prévu et le réel. Tourne à chaque scan,
y compris la nuit, sans argent réel.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .engine import HORIZONS

DUREES_BOT = ("1h", "4h", "12h", "24h", "3j", "1s")  # 5 min : trop court pour un scan toutes les 15 min
DUREES_BOURSE = ("24h", "1s", "1m")
MINUTES = {"1m": 43200}  # durées propres à la bourse
MISE_EUR = 10.0
MAX_TERMINEES = 800


def _date(txt):
    return datetime.fromisoformat(txt)


def charger(chemin):
    p = Path(chemin)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"en_cours": [], "terminees": [], "bilan": {}}


def mettre_a_jour(journal, propositions, prix_actuels, maintenant, durees=DUREES_BOT, ouvrir=True):
    """Vérifie les tests arrivés à échéance, puis en ouvre un par durée libre (si ouvrir)."""
    encore = []
    for t in journal["en_cours"]:
        if _date(t["echeance"]) > maintenant:
            encore.append(t)
            continue
        if t["symbole"] is None:  # le bot avait dit « rien »
            journal["terminees"].insert(0, {**t, "fin": maintenant.isoformat(timespec="seconds"), "resultat": "rien"})
            continue
        prix = prix_actuels.get(t["symbole"])
        if prix is None:
            if maintenant - _date(t["echeance"]) > timedelta(hours=2):
                journal["terminees"].insert(0, {**t, "fin": maintenant.isoformat(timespec="seconds"),
                                                "resultat": "abandonné (prix introuvable)"})
            else:
                encore.append(t)
            continue
        reel = (prix / t["prix_entree"] - 1) * 100 - t["cout_pct"]
        journal["terminees"].insert(0, {
            **t, "fin": maintenant.isoformat(timespec="seconds"), "prix_sortie": prix, "resultat": "terminé",
            "reel_pct": round(reel, 3), "reel_eur": round(t["mise_eur"] * reel / 100, 3),
            "bon_sens": (reel > 0) == (t["central_pct"] > 0),
            "dans_fourchette": t["bas_pct"] <= reel <= t["haut_pct"],
        })
    journal["en_cours"] = encore

    occupees = {t["horizon"] for t in encore}
    for h in (durees if ouvrir else ()):
        if h in occupees:
            continue
        minutes = HORIZONS[h][1] if h in HORIZONS else MINUTES[h]
        base = {"id": f"{h}-{maintenant:%Y%m%d%H%M}", "horizon": h, "debut": maintenant.isoformat(timespec="seconds"),
                "echeance": (maintenant + timedelta(minutes=minutes)).isoformat(timespec="seconds"), "mise_eur": MISE_EUR}
        p = propositions.get(h) or {}
        conseille = bool(p.get("conseil"))
        choix = (p.get("conseil") or p.get("test") or [None])[0]
        if choix is None:
            encore.append({**base, "symbole": None, "conseille": False})
        else:
            encore.append({**base, "symbole": choix["symbole"], "conseille": conseille, "prix_entree": choix["prix"],
                           "score": choix["score"], "central_pct": choix["central_pct"], "bas_pct": choix["bas_pct"],
                           "haut_pct": choix["haut_pct"], "cout_pct": choix["cout_pct"],
                           "prevu_eur": round(MISE_EUR * choix["central_pct"] / 100, 3)})
    journal["terminees"] = journal["terminees"][:MAX_TERMINEES]
    journal["bilan"] = bilan(journal["terminees"], durees)
    journal["maj"] = maintenant.isoformat(timespec="seconds")
    return journal


def bilan(terminees, durees=DUREES_BOT):
    """Par durée : bilan des tests conseillés, et vérification des « je ne mettrais rien »
    (testés quand même : le bot avait raison si le test a perdu)."""
    res = {}
    for h in durees:
        tests = [t for t in terminees if t["horizon"] == h and t.get("resultat") == "terminé"]
        cons = [t for t in tests if t.get("conseille", True)]
        hors = [t for t in tests if not t.get("conseille", True)]
        n = len(cons)
        res[h] = {
            "tests": n,
            "bon_sens_pct": round(100 * sum(t["bon_sens"] for t in cons) / n) if n else None,
            "fourchette_pct": round(100 * sum(t["dans_fourchette"] for t in cons) / n) if n else None,
            "gain_eur": round(sum(t["reel_eur"] for t in cons), 2),
            "prevu_eur": round(sum(t["prevu_eur"] for t in cons), 2),
            "rien": len(hors),
            "rien_raison_pct": round(100 * sum(t["reel_eur"] <= 0 for t in hors) / len(hors)) if hors else None,
            "rien_gain_evite_eur": round(-sum(t["reel_eur"] for t in hors), 2),
        }
    return res


def enregistrer(journal, chemin):
    p = Path(chemin)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding="utf-8")
