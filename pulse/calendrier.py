"""Événements connus à l'avance : annonces de la Fed, chiffres macro, déblocages de jetons.

Les décisions de la Fed (FOMC) de 2027 viennent du calendrier révisé publié par la Réserve
fédérale le 12 novembre 2026 ; la décision tombe le second jour à 14 h, heure de New York
(19 h UTC en hiver, 18 h UTC en été). La réunion des 26 et 27 octobre est consacrée à la
stratégie, sans décision. Le reste se complète dans evenements.json.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

FOMC = [
    ("2027-01-27T19:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-03-17T18:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-04-28T18:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-06-09T18:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-07-28T18:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-09-15T18:00:00Z", "Décision de la Fed (FOMC)"),
    ("2027-11-17T19:00:00Z", "Décision de la Fed (FOMC)"),
    ("2028-01-26T19:00:00Z", "Décision de la Fed (FOMC)"),
]


def _date(txt):
    txt = txt.strip()
    if len(txt) == 10:
        txt += "T12:00:00Z"
    return datetime.fromisoformat(txt.replace("Z", "+00:00")).astimezone(timezone.utc)


def charger(chemin="evenements.json"):
    macro = [{"date": _date(d), "titre": t} for d, t in FOMC]
    deblocages = []
    p = Path(chemin)
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        for e in data.get("macro", []):
            macro.append({"date": _date(e["date"]), "titre": e["titre"]})
        for e in data.get("deblocages", []):
            deblocages.append({
                "symbole": e["symbole"].upper(), "date": _date(e["date"]),
                "pct_offre": float(e.get("pct_offre", 0) or 0),
                "valeur_usd": float(e.get("valeur_usd", 0) or 0),
                "note": e.get("note", ""),
            })
    return macro, deblocages


def macro_proches(macro, maintenant, heures):
    fin = maintenant + timedelta(hours=heures)
    return [e for e in macro if maintenant <= e["date"] <= fin]


def deblocages_proches(deblocages, symbole, maintenant, jours=30):
    fin = maintenant + timedelta(days=jours)
    return [d for d in deblocages if d["symbole"] == symbole and maintenant <= d["date"] <= fin]
