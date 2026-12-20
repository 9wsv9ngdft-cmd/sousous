#!/usr/bin/env python3
"""Pulse 2027 : bot court terme (15 min à 1 h) sur Bitvavo.

    python bot.py                 simulation (par défaut) : vrais prix, ordres fictifs
    python bot.py --reel          mode réel : vrais ordres sur ton compte (confirmation demandée)
    python bot.py --duree 15      durée maximale d'un trade : 15, 30, 45 ou 60 minutes
    python bot.py --mise 10       montant par trade

Arrêt : Ctrl+C (une position ouverte est alors revendue). Fermer la fenêtre ne revend pas :
au redémarrage, le bot reprend la position enregistrée.
Le suivi s'affiche ici et dans l'onglet « Bot » de l'appli locale (lancer_bot.bat).
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from pulse.bot import Bot, ClientPrive, DonneesBitvavo, ExecutionReelle, ExecutionSimulee
from pulse.http import ErreurSource, get_json

RACINE = Path(__file__).resolve().parent


def charger_cles():
    cle, secret = os.environ.get("BITVAVO_API_KEY", ""), os.environ.get("BITVAVO_API_SECRET", "")
    fichier = RACINE / "cles_bitvavo.json"
    if (not cle or not secret) and fichier.exists():
        d = json.loads(fichier.read_text(encoding="utf-8"))
        cle, secret = d.get("cle", ""), d.get("secret", "")
    return cle.strip(), secret.strip()


def contexte_scan(url):
    """Verdicts du scan principal (pour ne pas acheter une crypto que le scan dit de VENDRE)."""
    cache = {"t": 0, "v": {}}

    def lire():
        if not url:
            return {}
        if time.time() - cache["t"] > 900:
            try:
                d = get_json(url)
                cache["v"] = {a["symbole"]: a["verdict"] for a in d.get("actifs", [])}
            except ErreurSource:
                pass
            cache["t"] = time.time()
        return cache["v"]
    return lire


def main():
    cfg_tout = json.loads((RACINE / "config.json").read_text(encoding="utf-8"))
    cb = cfg_tout["bot"]
    ap = argparse.ArgumentParser(description="Bot court terme Pulse 2027")
    ap.add_argument("--reel", action="store_true", help="passer de vrais ordres (argent réel)")
    ap.add_argument("--duree", type=int, choices=(15, 30, 45, 60), help="durée maximale d'un trade en minutes")
    ap.add_argument("--mise", type=float, help="montant par trade")
    ap.add_argument("--une-fois", action="store_true", help="un seul tour (test)")
    ap.add_argument("--decouverte", action="store_true",
                    help="simulation plus active pour voir le bot trader (2 signaux sur 4, frais x1,5) ; interdit en réel")
    args = ap.parse_args()

    mode = "reel" if (args.reel or cb.get("mode") == "reel") else "simulation"
    devise = cb.get("devise", "USDC")
    cfg = {
        "mode": mode, "devise": devise, "marches": cb["marches"],
        "mise": args.mise or cb["mise"], "duree_min": args.duree or cb["duree_min"],
        "perte_max_jour": cb["perte_max_jour"], "trades_max_jour": cb["trades_max_jour"],
        "frais_pct": cfg_tout["frais_pct"]["bitvavo_usdc" if devise == "USDC" else "bitvavo_eur_taker"],
    }
    if args.decouverte:
        if mode == "reel":
            sys.exit("Le mode découverte est réservé à la simulation : il prend plus de risques pour montrer des trades.")
        cfg.update({"decouverte": True, "min_points": 2, "facteur_frais": 1.5})
    if cfg["duree_min"] not in (15, 30, 45, 60):
        sys.exit("La durée doit être 15, 30, 45 ou 60 minutes.")
    if cfg["mise"] > cb["plafond_mise"]:
        sys.exit(f"Mise de {cfg['mise']} supérieure au plafond de {cb['plafond_mise']} fixé dans config.json.")

    donnees = DonneesBitvavo()
    if mode == "reel":
        cle, secret = charger_cles()
        if not cle or not secret:
            sys.exit("Mode réel : clé API introuvable. Remplis cles_bitvavo.json (voir README), droit « Trader » seulement.")
        client = ClientPrive(cle, secret, cb.get("operator_id", 1))
        try:
            soldes = client.soldes()
        except ErreurSource as e:
            sys.exit(f"Connexion à ton compte Bitvavo impossible : {e}")
        dispo = soldes.get(devise, 0.0)
        for base in cfg["marches"]:
            mini = float(donnees.info(f"{base}-{devise}").get("minOrderInQuoteAsset") or 0)
            if cfg["mise"] < mini:
                sys.exit(f"Bitvavo exige au moins {mini} {devise} par ordre sur {base}-{devise} : augmente la mise.")
        if dispo < cfg["mise"]:
            sys.exit(f"Solde insuffisant : {dispo:.2f} {devise} disponibles pour une mise de {cfg['mise']}.")
        print("\n=== MODE RÉEL ===")
        print(f"Le bot va passer de VRAIS ordres sur ton compte Bitvavo : {cfg['mise']} {devise} par trade,")
        print(f"trades de {cfg['duree_min']} min maximum, sur {', '.join(cfg['marches'])}.")
        print(f"Arrêt automatique pour la journée après {cfg['perte_max_jour']} {devise} de pertes ou {cfg['trades_max_jour']} trades.")
        print("Tu peux perdre tout ou partie de la mise. Ce n'est pas un conseil en investissement.")
        if input("Tape OUI pour lancer en argent réel : ").strip() != "OUI":
            sys.exit("Annulé. Rien n'a été fait.")
        execution = ExecutionReelle(donnees, client)
    else:
        execution = ExecutionSimulee(donnees, cfg["frais_pct"])
        print(f"Simulation{' DÉCOUVERTE (plus active, moins prudente)' if cfg.get('decouverte') else ''} : vrais prix Bitvavo, "
              f"ordres fictifs de {cfg['mise']} {devise}, trades de {cfg['duree_min']} min maximum.")
        print("Suis-le dans ton navigateur, onglet Bot. Arrêt : Ctrl+C ici.")

    bot = Bot(cfg, donnees, execution, RACINE / "docs" / "data" / "bot.json", contexte=contexte_scan(cb.get("url_signaux")))
    erreurs = 0
    try:
        while True:
            try:
                bot.tour()
                erreurs = 0
            except (ErreurSource, KeyError, ValueError, IndexError, TypeError) as e:
                erreurs += 1
                bot.j["statut"] = f"Erreur ({erreurs}) : {e}"
                print(bot.j["statut"])
                bot.enregistrer()
            if args.une_fois:
                break
            time.sleep(20 if bot.j["position"] else cb.get("intervalle_s", 60))
    except KeyboardInterrupt:
        print("\nArrêt demandé.")
        try:
            bot.fermer()
        except (ErreurSource, KeyError, ValueError) as e:
            print(f"ATTENTION : la position n'a pas pu être revendue ({e}). Vérifie ton compte Bitvavo.")


if __name__ == "__main__":
    main()
