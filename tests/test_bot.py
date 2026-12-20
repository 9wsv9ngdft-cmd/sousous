"""Tests du bot court terme, sans Internet."""

import hashlib
import hmac
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse.bot import Bot, ExecutionReelle, ExecutionSimulee, evaluer, signature, tronquer  # noqa: E402


class FausseHorloge:
    def __init__(self):
        self.t = datetime(2027, 1, 4, 10, tzinfo=timezone.utc)

    def __call__(self):
        return self.t


class FauxMarche:
    """Prix en hausse régulière, carnet serré."""
    def __init__(self, prix=100.0, pente=0.0006):
        self.prix, self.pente = prix, pente

    def bougies(self, marche, intervalle, limite):
        # Hausse en dents de scie : deux bougies montent, une redescend (RSI réaliste, ~60)
        pas = [1 - 2.5 * self.pente if (limite - 1 - i) % 3 == 2 else 1 + 2 * self.pente for i in range(limite)]
        p = self.prix
        for m in pas:
            p /= m
        res = []
        for i, m in enumerate(pas):
            o = p
            p *= m
            res.append((i, o, max(o, p) * 1.0015, min(o, p) * 0.9985, p, 100 + i))
        return res

    def carnet(self, marche):
        return self.prix * 0.99995, self.prix * 1.00005

    def info(self, marche):
        return {"minOrderInQuoteAsset": "5", "quantityDecimals": 8, "notionalDecimals": 2}


CFG = {"mode": "simulation", "devise": "USDC", "marches": ["BTC"], "mise": 10.0, "duree_min": 30,
       "perte_max_jour": 1.0, "trades_max_jour": 20, "frais_pct": 0.05}


def nouveau_bot(marche, horloge):
    d = Path(tempfile.mkdtemp())
    return Bot(dict(CFG), marche, ExecutionSimulee(marche, CFG["frais_pct"]), d / "bot.json", maintenant=horloge, log=lambda *_: None)


class Strategie(unittest.TestCase):
    def test_evaluer_tendance_haussiere(self):
        m = FauxMarche()
        a = evaluer(m.bougies("x", "5m", 100), m.bougies("x", "1m", 60), *m.carnet("x"), 30, 0.05)
        self.assertGreaterEqual(a["points"], 3)
        self.assertTrue(a["entrer"])
        self.assertGreaterEqual(a["objectif_pct"], 2.5 * a["cout_pct"])

    def test_pas_d_entree_si_frais_trop_lourds(self):
        m = FauxMarche()
        a = evaluer(m.bougies("x", "5m", 100), m.bougies("x", "1m", 60), *m.carnet("x"), 15, 1.5)
        self.assertFalse(a["entrer"])


class Cycle(unittest.TestCase):
    def test_achat_puis_objectif(self):
        m, h = FauxMarche(), FausseHorloge()
        b = nouveau_bot(m, h)
        b.tour()
        p = b.j["position"]
        self.assertIsNotNone(p)
        self.assertLess(p["gain_latent"], 0)  # frais d'achat déjà comptés
        m.prix = p["objectif"] * 1.001
        h.t += timedelta(minutes=5)
        b.tour()
        self.assertIsNone(b.j["position"])
        t = b.j["trades"][0]
        self.assertEqual(t["motif"], "objectif atteint")
        self.assertGreater(t["gain"], 0)

    def test_stop_et_perte_max_du_jour(self):
        m, h = FauxMarche(), FausseHorloge()
        b = nouveau_bot(m, h)
        b.cfg["perte_max_jour"] = 0.05
        b.tour()
        m.prix = b.j["position"]["stop"] * 0.99
        h.t += timedelta(minutes=3)
        b.tour()
        self.assertEqual(b.j["trades"][0]["motif"], "stop touché")
        self.assertLess(b.j["trades"][0]["gain"], 0)
        m.prix = 100.0
        b.tour()  # perte du jour dépassée : pas de nouvel achat
        self.assertIsNone(b.j["position"])
        self.assertIn("perte maximale", b.j["statut"])
        h.t += timedelta(days=1)
        b.tour()  # le lendemain, il peut reprendre
        self.assertIsNotNone(b.j["position"])

    def test_fin_de_duree(self):
        m, h = FauxMarche(), FausseHorloge()
        b = nouveau_bot(m, h)
        b.tour()
        h.t += timedelta(minutes=31)
        b.tour()
        self.assertTrue(b.j["trades"][0]["motif"].startswith("fin des 30"))

    def test_fermeture_revend(self):
        m, h = FauxMarche(), FausseHorloge()
        b = nouveau_bot(m, h)
        b.tour()
        b.fermer()
        self.assertIsNone(b.j["position"])
        self.assertEqual(b.j["trades"][0]["motif"], "arrêt du bot")

    def test_contexte_vendre_bloque(self):
        m, h = FauxMarche(), FausseHorloge()
        b = nouveau_bot(m, h)
        b.contexte = lambda: {"BTC": "VENDRE"}
        b.tour()
        self.assertIsNone(b.j["position"])


class FauxClient:
    def __init__(self):
        self.ordres = []

    def ordre_marche(self, marche, sens, montant_quote=None, quantite=None):
        self.ordres.append((sens, montant_quote, quantite))
        if sens == "buy":
            return {"orderId": "a1", "status": "new", "filledAmount": "0"}
        return {"orderId": "v1", "status": "filled", "filledAmount": quantite, "filledAmountQuote": "10.05",
                "feePaid": "0.005", "feeCurrency": "USDC"}

    def lire_ordre(self, marche, ordre_id):
        return {"orderId": ordre_id, "status": "filled", "filledAmount": "0.0999", "filledAmountQuote": "9.995",
                "feePaid": "0.005", "feeCurrency": "USDC"}


class Reel(unittest.TestCase):
    def test_achat_attend_le_remplissage_puis_vente(self):
        import pulse.bot as pb
        pb.time.sleep = lambda s: None
        x = ExecutionReelle(FauxMarche(), FauxClient())
        a = x.acheter("BTC-USDC", 10)
        self.assertAlmostEqual(a["quantite"], 0.0999)
        self.assertAlmostEqual(a["cout"], 10.0)
        self.assertEqual(x.c.ordres[0], ("buy", "10.00", None))
        v = x.vendre("BTC-USDC", a["quantite"])
        self.assertEqual(x.c.ordres[1][0], "sell")
        self.assertAlmostEqual(v["recette"], 10.045)


class Outils(unittest.TestCase):
    def test_signature_conforme(self):
        # Exemple : chaîne = horodatage + méthode + chemin + corps, HMAC-SHA256 en hexadécimal
        attendu = hmac.new(b"secret", b"1548175200641POST/v2/order{\"a\":1}", hashlib.sha256).hexdigest()
        self.assertEqual(signature("secret", 1548175200641, "POST", "/v2/order", '{"a":1}'), attendu)

    def test_tronquer(self):
        self.assertEqual(tronquer(0.123456789, 6), "0.123456")
        self.assertEqual(tronquer(10, 2), "10.00")


if __name__ == "__main__":
    unittest.main()
