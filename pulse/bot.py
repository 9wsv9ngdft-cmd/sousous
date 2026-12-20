"""Bot court terme (15 min à 1 h) sur Bitvavo, en spot uniquement.

Deux modes :
- simulation (par défaut) : vrais prix Bitvavo, ordres fictifs, frais réels ; aucun argent engagé ;
- réel : ordres au marché sur TON compte Bitvavo, avec TA clé API (droit « Trader » seulement,
  jamais « Retrait »), stockée sur ton PC. Garde-fous : mise plafonnée, une seule position à la fois,
  perte maximale par jour, nombre de trades maximal par jour, confirmation au démarrage.

Règle (volontairement simple et lisible) :
- entrée si au moins 3 signaux sur 4 sont favorables sur les bougies de 5 min et 1 min
  (EMA 9 > EMA 21, prix au-dessus du VWAP, RSI entre 52 et 70, 3 dernières bougies en hausse)
  ET si le mouvement habituel sur la durée choisie vaut au moins 3 fois les frais aller-retour ;
- sortie à l'objectif, au stop (même distance), ou à la fin de la durée choisie.
"""

import hashlib
import hmac
import json
import math
import time
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal

from . import indicators as ind
from .engine import fr
from .http import ErreurSource, _requete, get_json

BASE = "https://api.bitvavo.com/v2"


# --------------------------------------------------------------------------- Données publiques
class DonneesBitvavo:
    def __init__(self):
        self._marches = {}

    def info(self, marche):
        if marche not in self._marches:
            rep = get_json(f"{BASE}/markets", {"market": marche})
            self._marches[marche] = rep[0] if isinstance(rep, list) else rep
        return self._marches[marche]

    def bougies(self, marche, intervalle, limite):
        brut = get_json(f"{BASE}/{marche}/candles", {"interval": intervalle, "limit": limite})
        return [(int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])) for b in reversed(brut)]

    def carnet(self, marche):
        t = get_json(f"{BASE}/ticker/book", {"market": marche})
        return float(t["bid"]), float(t["ask"])


# --------------------------------------------------------------------------- Client privé (mode réel)
def signature(secret, horodatage, methode, chemin, corps=""):
    """HMAC-SHA256 hexadécimal de horodatage + méthode + chemin (/v2/...) + corps, selon la doc Bitvavo."""
    message = f"{horodatage}{methode}{chemin}{corps}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


class ClientPrive:
    def __init__(self, cle, secret, operator_id=1, fenetre_ms=10000):
        if not cle or not secret:
            raise ValueError("clé API Bitvavo manquante")
        self.cle, self.secret, self.operator_id, self.fenetre = cle, secret, int(operator_id), fenetre_ms

    def _req(self, methode, chemin, corps=None):
        horo = int(time.time() * 1000)
        texte = json.dumps(corps, separators=(",", ":")) if corps else ""
        entetes = {
            "Bitvavo-Access-Key": self.cle,
            "Bitvavo-Access-Signature": signature(self.secret, horo, methode, "/v2" + chemin, texte),
            "Bitvavo-Access-Timestamp": str(horo),
            "Bitvavo-Access-Window": str(self.fenetre),
        }
        import urllib.request
        req = urllib.request.Request(BASE + chemin, data=texte.encode() if texte else None, method=methode,
                                     headers={**entetes, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as rep:
                return json.loads(rep.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise ErreurSource(f"Bitvavo a refusé la requête ({e.code}) : {detail}")

    def soldes(self):
        return {s["symbol"]: float(s["available"]) for s in self._req("GET", "/balance")}

    def lire_ordre(self, marche, ordre_id):
        import urllib.parse
        return self._req("GET", "/order?" + urllib.parse.urlencode({"market": marche, "orderId": ordre_id}))

    def ordre_marche(self, marche, sens, montant_quote=None, quantite=None):
        corps = {"market": marche, "side": sens, "orderType": "market", "operatorId": self.operator_id}
        if montant_quote is not None:
            corps["amountQuote"] = montant_quote
        else:
            corps["amount"] = quantite
        return self._req("POST", "/order", corps)


def tronquer(valeur, decimales):
    q = Decimal(1).scaleb(-int(decimales))
    return str(Decimal(str(valeur)).quantize(q, rounding=ROUND_DOWN))


# --------------------------------------------------------------------------- Exécution
class ExecutionSimulee:
    """Achète au prix vendeur (ask) et vend au prix acheteur (bid), frais déduits : au plus près du réel."""
    reel = False

    def __init__(self, donnees, frais_pct):
        self.d, self.frais = donnees, frais_pct

    def acheter(self, marche, montant):
        _, ask = self.d.carnet(marche)
        frais = montant * self.frais / 100
        quantite = (montant - frais) / ask
        return {"prix": ask, "quantite": quantite, "cout": montant, "frais": frais}

    def vendre(self, marche, quantite):
        bid, _ = self.d.carnet(marche)
        brut = quantite * bid
        frais = brut * self.frais / 100
        return {"prix": bid, "recette": brut - frais, "frais": frais}


class ExecutionReelle:
    reel = True

    def __init__(self, donnees, client):
        self.d, self.c = donnees, client

    def _rempli(self, marche, rep):
        """Attend (jusqu'à ~10 s) qu'un ordre au marché soit exécuté, puis renvoie sa dernière version."""
        for _ in range(10):
            if rep.get("status") == "filled" or float(rep.get("filledAmount") or 0) > 0 and rep.get("status") not in ("new", "partiallyFilled"):
                return rep
            if not rep.get("orderId"):
                return rep
            time.sleep(1)
            rep = self.c.lire_ordre(marche, rep["orderId"])
        return rep

    @staticmethod
    def _frais(rep, marche):
        """Frais en devise de cotation, et frais éventuellement prélevés en crypto."""
        base, quote = marche.split("-")
        f, dev = float(rep.get("feePaid") or 0), rep.get("feeCurrency")
        return (f if dev == quote else 0.0), (f if dev == base else 0.0)

    def acheter(self, marche, montant):
        info = self.d.info(marche)
        rep = self._rempli(marche, self.c.ordre_marche(marche, "buy", montant_quote=tronquer(montant, info.get("notionalDecimals", 2))))
        q, mq = float(rep.get("filledAmount") or 0), float(rep.get("filledAmountQuote") or 0)
        if q <= 0:
            raise ErreurSource(f"ordre d'achat non exécuté (vérifie ton compte) : {rep}")
        frais, frais_base = self._frais(rep, marche)
        return {"prix": mq / q, "quantite": q - frais_base, "cout": mq + frais, "frais": frais + frais_base * mq / q,
                "ordre": rep.get("orderId")}

    def vendre(self, marche, quantite):
        info = self.d.info(marche)
        rep = self._rempli(marche, self.c.ordre_marche(marche, "sell", quantite=tronquer(quantite, info.get("quantityDecimals", 8))))
        q, mq = float(rep.get("filledAmount") or 0), float(rep.get("filledAmountQuote") or 0)
        if q <= 0:
            raise ErreurSource(f"ordre de vente non exécuté (vérifie ton compte) : {rep}")
        frais, _ = self._frais(rep, marche)
        return {"prix": mq / q, "recette": mq - frais, "frais": frais, "ordre": rep.get("orderId")}


# --------------------------------------------------------------------------- Stratégie
def evaluer(b5, b1, bid, ask, duree_min, frais_pct, min_points=3, facteur_frais=3.0):
    """Renvoie l'analyse d'un marché : points, raisons, mouvement attendu, frais, objectif/stop en %."""
    c5 = [b[4] for b in b5]
    h5, l5 = [b[2] for b in b5], [b[3] for b in b5]
    prix = (bid + ask) / 2
    spread = (ask - bid) / prix * 100
    e9, e21 = ind.ema(c5, 9)[-1], ind.ema(c5, 21)[-1]
    r = ind.rsi(c5)[-1]
    atr = ind.atr(h5, l5, c5)[-1]
    vw = ind.vwap([b[2] for b in b1], [b[3] for b in b1], [b[4] for b in b1], [b[5] for b in b1], n=min(30, len(b1)))[-1]
    pour, contre = [], []
    (pour if e9 and e21 and e9 > e21 else contre).append("tendance 5 min haussière (EMA 9 > 21)" if e9 and e21 and e9 > e21 else "tendance 5 min baissière")
    (pour if vw and prix > vw else contre).append("prix au-dessus du VWAP" if vw and prix > vw else "prix sous le VWAP")
    if r is not None and 52 <= r <= 70:
        pour.append(f"élan sain (RSI {r:.0f})")
    else:
        contre.append(f"RSI {r:.0f} hors zone" if r is not None else "RSI indisponible")
    if len(c5) >= 4 and c5[-1] > c5[-2] > c5[-3]:
        pour.append("3 bougies de 5 min en hausse")
    else:
        contre.append("pas d'accélération récente")
    mouv = (atr / prix * 100 * math.sqrt(duree_min / 5)) if atr else 0.0
    cout = 2 * frais_pct + spread
    objectif = max(0.8 * mouv, 2.5 * cout)
    return {
        "prix": prix, "bid": bid, "ask": ask, "spread_pct": round(spread, 4), "points": len(pour),
        "pour": pour, "contre": contre, "mouvement_pct": round(mouv, 3), "cout_pct": round(cout, 3),
        "objectif_pct": round(objectif, 3), "stop_pct": round(objectif, 3), "rsi": r,
        "entrer": len(pour) >= min_points and mouv >= facteur_frais * cout and spread <= 0.15 and (r is None or r < 75),
    }


# --------------------------------------------------------------------------- Le bot
class Bot:
    def __init__(self, cfg, donnees, execution, chemin_journal, maintenant=lambda: datetime.now(timezone.utc),
                 log=print, contexte=None):
        self.cfg, self.d, self.x, self.chemin, self.maintenant, self.log = cfg, donnees, execution, chemin_journal, maintenant, log
        self.contexte = contexte or (lambda: {})
        self.j = self._charger()

    # ---- journal
    def _charger(self):
        try:
            j = json.loads(self.chemin.read_text(encoding="utf-8"))
            if j.get("mode") != self.cfg["mode"]:
                raise ValueError("autre mode")
            return j
        except (OSError, ValueError, json.JSONDecodeError):
            return {"mode": self.cfg["mode"], "demarre_le": self.maintenant().isoformat(timespec="seconds"),
                    "position": None, "trades": [], "statut": "", "dernieres_analyses": []}

    def enregistrer(self):
        t = self.j["trades"]
        auj = self.maintenant().date().isoformat()
        jour = [x for x in t if x["fin"][:10] == auj]
        self.j.update({
            "maj": self.maintenant().isoformat(timespec="seconds"), "devise": self.cfg["devise"],
            "mise": self.cfg["mise"], "duree_min": self.cfg["duree_min"], "decouverte": bool(self.cfg.get("decouverte")),
            "stats": {"trades": len(t), "gagnants": sum(x["gain"] > 0 for x in t),
                      "gain_total": round(sum(x["gain"] for x in t), 4),
                      "gain_jour": round(sum(x["gain"] for x in jour), 4), "trades_jour": len(jour)},
        })
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        self.chemin.write_text(json.dumps(self.j, ensure_ascii=False, indent=1), encoding="utf-8")

    def noter_prix(self, marche, prix):
        h = self.j.setdefault("historique", {}).setdefault(marche, [])
        h.append([self.maintenant().isoformat(timespec="seconds"), round(prix, 8)])
        del h[:-240]

    # ---- garde-fous
    def autorise(self):
        s = self.j.get("stats") or {}
        auj = self.maintenant().date().isoformat()
        jour = [x for x in self.j["trades"] if x["fin"][:10] == auj]
        gain_jour = sum(x["gain"] for x in jour)
        if gain_jour <= -abs(self.cfg["perte_max_jour"]):
            return False, f"perte maximale du jour atteinte ({fr(gain_jour, 2, True)}) : pause jusqu'à demain"
        if len(jour) >= self.cfg["trades_max_jour"]:
            return False, f"{len(jour)} trades aujourd'hui : maximum atteint, pause jusqu'à demain"
        return True, ""

    # ---- un tour de boucle
    def tour(self):
        maintenant = self.maintenant()
        p = self.j["position"]
        if p:
            bid, ask = self.d.carnet(p["marche"])
            self.noter_prix(p["marche"], (bid + ask) / 2)
            gain_latent = p["quantite"] * bid * (1 - self.cfg["frais_pct"] / 100) - p["cout"]
            p["prix_actuel"], p["gain_latent"] = bid, round(gain_latent, 4)
            raison = None
            if bid >= p["objectif"]:
                raison = "objectif atteint"
            elif bid <= p["stop"]:
                raison = "stop touché"
            elif maintenant >= datetime.fromisoformat(p["echeance"]):
                raison = f"fin des {self.cfg['duree_min']} min"
            if raison:
                v = self.x.vendre(p["marche"], p["quantite"])
                gain = v["recette"] - p["cout"]
                self.j["trades"].insert(0, {**{k: p[k] for k in ("marche", "debut", "entree", "objectif", "stop", "cout", "raisons")},
                                            "fin": maintenant.isoformat(timespec="seconds"), "sortie": v["prix"],
                                            "recette": round(v["recette"], 4), "gain": round(gain, 4), "motif": raison,
                                            "reel": self.x.reel})
                self.j["trades"] = self.j["trades"][:500]
                self.j["position"] = None
                self.j["statut"] = f"Vendu {p['marche']} ({raison}) : {fr(gain, 2, True)} {self.cfg['devise']}"
            else:
                reste = (datetime.fromisoformat(p["echeance"]) - maintenant).total_seconds() / 60
                self.j["statut"] = f"Position {p['marche']} : {fr(gain_latent, 2, True)} {self.cfg['devise']}, encore {reste:.0f} min"
            self.log(self.j["statut"])
            self.enregistrer()
            return

        ok, motif = self.autorise()
        if not ok:
            self.j["statut"] = motif
            self.log(motif)
            self.enregistrer()
            return

        ctx = self.contexte() or {}
        analyses = []
        for base in self.cfg["marches"]:
            marche = f"{base}-{self.cfg['devise']}"
            if ctx.get(base) == "VENDRE":
                analyses.append({"marche": marche, "entrer": False, "points": 0, "pour": [],
                                 "contre": ["le scan principal dit VENDRE"], "mouvement_pct": 0, "cout_pct": 0})
                continue
            try:
                b5 = self.d.bougies(marche, "5m", 100)
                b1 = self.d.bougies(marche, "1m", 60)
                bid, ask = self.d.carnet(marche)
            except (ErreurSource, KeyError, ValueError, IndexError) as e:
                self.log(f"  ! {marche} : {e}")
                continue
            a = evaluer(b5, b1, bid, ask, self.cfg["duree_min"], self.cfg["frais_pct"],
                        self.cfg.get("min_points", 3), self.cfg.get("facteur_frais", 3.0))
            self.noter_prix(marche, (bid + ask) / 2)
            a["marche"] = marche
            analyses.append(a)
        self.j["dernieres_analyses"] = [{k: a.get(k) for k in ("marche", "points", "pour", "contre", "mouvement_pct", "cout_pct", "entrer")}
                                        for a in analyses]
        candidats = sorted((a for a in analyses if a["entrer"]), key=lambda a: (a["points"], a["mouvement_pct"] / max(a["cout_pct"], 1e-9)), reverse=True)
        if not candidats:
            meilleur = max(analyses, key=lambda a: a["points"], default=None)
            self.j["statut"] = ("Rien à faire : " + (f"{meilleur['marche']} a {meilleur['points']}/4 signaux" if meilleur else "aucune donnée"))
            self.log(self.j["statut"])
            self.enregistrer()
            return
        a = candidats[0]
        achat = self.x.acheter(a["marche"], self.cfg["mise"])
        entree = achat["prix"]
        from datetime import timedelta
        self.j["position"] = {
            "marche": a["marche"], "debut": maintenant.isoformat(timespec="seconds"), "entree": entree,
            "quantite": achat["quantite"], "cout": round(achat["cout"], 4),
            "objectif": entree * (1 + a["objectif_pct"] / 100), "stop": entree * (1 - a["stop_pct"] / 100),
            "echeance": (maintenant + timedelta(minutes=self.cfg["duree_min"])).isoformat(timespec="seconds"),
            "raisons": a["pour"], "prix_actuel": entree, "gain_latent": round(-achat["frais"], 4),
        }
        self.j["statut"] = (f"Acheté {a['marche']} à {entree:.6g} ({'réel' if self.x.reel else 'simulation'}) : "
                            f"objectif +{fr(a['objectif_pct'], 2)} %, stop −{fr(a['stop_pct'], 2)} %")
        self.log(self.j["statut"])
        self.enregistrer()

    def fermer(self):
        """À l'arrêt du programme : revend la position ouverte pour ne rien laisser traîner."""
        p = self.j["position"]
        if not p:
            return
        v = self.x.vendre(p["marche"], p["quantite"])
        gain = v["recette"] - p["cout"]
        self.j["trades"].insert(0, {**{k: p[k] for k in ("marche", "debut", "entree", "objectif", "stop", "cout", "raisons")},
                                    "fin": self.maintenant().isoformat(timespec="seconds"), "sortie": v["prix"],
                                    "recette": round(v["recette"], 4), "gain": round(gain, 4), "motif": "arrêt du bot",
                                    "reel": self.x.reel})
        self.j["position"] = None
        self.j["statut"] = f"Bot arrêté : position revendue ({fr(gain, 2, True)} {self.cfg['devise']})"
        self.log(self.j["statut"])
        self.enregistrer()
