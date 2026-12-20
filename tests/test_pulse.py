"""Tests sans Internet : python -m unittest discover tests"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse import engine, indicators as ind  # noqa: E402
from pulse.calendrier import _date  # noqa: E402


def bougies_tendance(n, depart, pas, bruit=0.0):
    res, p = [], depart
    for i in range(n):
        o = p
        p = p * (1 + pas + (bruit if i % 2 else -bruit))
        res.append((i * 14_400_000, o, max(o, p) * 1.002, min(o, p) * 0.998, p, 1000 + i))
    return res


PARAMS = {"seuil_achat": 70, "seuil_achat_prudent": 80, "seuil_vente": 30, "spread_max_pct": 0.2,
          "capital_eur": 1000, "risque_pct": 1.0, "horizon": "4h"}


def actif(prix=100.0, spread=0.0002, frais=0.05, groupe="grande"):
    return {"symbole": "TEST", "prix": prix, "bid": prix * (1 - spread / 2), "ask": prix * (1 + spread / 2),
            "groupe": groupe, "frais_ordre_pct": frais, "volume_eur": 1e7}


class Indicateurs(unittest.TestCase):
    def test_sma_ema(self):
        self.assertEqual(ind.sma([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])
        e = ind.ema([1.0] * 30, 10)
        self.assertAlmostEqual(e[-1], 1.0)

    def test_rsi_extremes(self):
        hausse = [float(i) for i in range(1, 40)]
        self.assertEqual(ind.rsi(hausse)[-1], 100.0)
        baisse = list(reversed(hausse))
        self.assertLess(ind.rsi(baisse)[-1], 1)

    def test_atr_adx(self):
        b = bougies_tendance(120, 100, 0.01)
        h, l, c = [x[2] for x in b], [x[3] for x in b], [x[4] for x in b]
        self.assertGreater(ind.atr(h, l, c)[-1], 0)
        a, pdi, mdi = ind.adx(h, l, c)
        self.assertGreater(a[-1], 25)
        self.assertGreater(pdi[-1], mdi[-1])

    def test_agreger(self):
        b = bougies_tendance(9, 100, 0.01)
        a = ind.agreger(b, 3)
        self.assertEqual(len(a), 3)
        self.assertEqual(a[0][1], b[0][1])
        self.assertEqual(a[-1][4], b[-1][4])

    def test_chandelier_avalement(self):
        o, h, l, c = [10, 9.5], [10.1, 10.6], [9.4, 9.4], [9.5, 10.5]
        self.assertEqual(ind.chandeliers(o, h, l, c)[0], "Avalement haussier")


class Moteur(unittest.TestCase):
    def couches_neutres(self, technique):
        c = {k: {"score": 0, "detail": "", "phrase": ""} for k in engine.POIDS}
        c["technique"] = technique
        c["calendrier"]["veto"] = []
        return c

    def test_technique_haussiere(self):
        b = {"4h": bougies_tendance(500, 100, 0.002, 0.004), "12h": bougies_tendance(300, 100, 0.006, 0.006),
             "1d": bougies_tendance(1440, 10, 0.003, 0.01), "1w": bougies_tendance(220, 5, 0.02, 0.02)}
        t, infos, fond = engine.couche_technique(b)
        self.assertEqual(fond, "haussière")
        self.assertGreater(t["score"], 0.5)
        self.assertIn("atr_4h", infos)

    def test_score_global(self):
        c = {k: {"score": 2} for k in engine.POIDS}
        self.assertEqual(engine.score_global(c)[0], 100)
        c = {k: {"score": -2} for k in engine.POIDS}
        self.assertEqual(engine.score_global(c)[0], 0)
        c = {k: {"score": None} for k in engine.POIDS}
        c["technique"] = {"score": 0}
        self.assertEqual(engine.score_global(c), (50, 30))

    def test_veto_frais(self):
        c = self.couches_neutres({"score": 2, "detail": "", "phrase": "x"})
        for k in ("derives", "flux", "sentiment"):
            c[k]["score"] = 2
        # ATR minuscule : objectif +0,0225 %, impossible à rentabiliser avec 1 % de frais par ordre
        d = engine.decider(actif(frais=1.0), c, "haussière", {"atr_4h": 0.01}, PARAMS)
        self.assertEqual(d["verdict"], "ATTENDRE")
        self.assertTrue(any("frais" in v for v in d["veto"]))

    def test_achat_si_tout_favorable(self):
        c = {k: {"score": 2, "detail": "", "phrase": f"raison {k}"} for k in engine.POIDS}
        c["calendrier"]["veto"] = []
        d = engine.decider(actif(), c, "haussière", {"atr_4h": 2.0}, PARAMS)
        self.assertEqual(d["verdict"], "ACHETER")
        self.assertEqual(len(d["raisons"]), 3)
        self.assertAlmostEqual(d["risque"]["perte_max_eur"], 10.0, places=1)

    def test_vente(self):
        c = {k: {"score": -2, "detail": "", "phrase": f"raison {k}"} for k in engine.POIDS}
        c["calendrier"]["veto"] = []
        d = engine.decider(actif(), c, "baissière", {"atr_4h": 2.0}, PARAMS)
        self.assertEqual(d["verdict"], "VENDRE")

    def test_donnees_insuffisantes(self):
        c = {k: {"score": None, "detail": "", "phrase": ""} for k in engine.POIDS}
        c["technique"] = {"score": 2, "detail": "", "phrase": ""}
        c["calendrier"] = {"score": 0, "detail": "", "phrase": "", "veto": []}
        d = engine.decider(actif(), c, "haussière", {"atr_4h": 2.0}, PARAMS)
        self.assertEqual(d["verdict"], "ATTENDRE")
        self.assertIn("données insuffisantes", d["veto"])

    def test_derives_surchauffe(self):
        self.assertEqual(engine.couche_derives({"financement_annuel_pct": 40, "open_interest_usd": 1e9})["score"], -2)
        self.assertEqual(engine.couche_derives({"financement_annuel_pct": -25, "open_interest_usd": 1e9})["score"], 2)

    def test_calendrier_veto_fed(self):
        maintenant = datetime(2027, 1, 27, 12, tzinfo=timezone.utc)
        macro = [{"date": _date("2027-01-27T19:00:00Z"), "titre": "Décision de la Fed (FOMC)"}]
        c = engine.couche_calendrier("BTC", 1e9, macro, [], maintenant)
        self.assertTrue(c["veto"])
        self.assertLess(c["score"], 0)

    def test_calendrier_deblocage(self):
        maintenant = datetime(2027, 1, 1, tzinfo=timezone.utc)
        deb = [{"symbole": "ARB", "date": maintenant + timedelta(days=10), "pct_offre": 3.0, "valeur_usd": 0, "note": ""}]
        c = engine.couche_calendrier("ARB", 1e7, [], deb, maintenant)
        self.assertEqual(c["score"], -2)
        self.assertTrue(c["veto"])


if __name__ == "__main__":
    unittest.main()


class Journal(unittest.TestCase):
    def test_cycle_prevision(self):
        from pulse import previsions
        t0 = datetime(2027, 1, 5, 10, tzinfo=timezone.utc)
        prop = {"symbole": "BTC", "prix": 100.0, "score": 75, "central_pct": 0.3, "bas_pct": -2.0, "haut_pct": 2.0, "cout_pct": 0.2}
        props = {h: {"conseil": [prop], "test": [prop]} for h in previsions.DUREES_BOT}
        j = previsions.mettre_a_jour({"en_cours": [], "terminees": [], "bilan": {}}, props, {"BTC": 100.0}, t0)
        self.assertEqual(len(j["en_cours"]), len(previsions.DUREES_BOT))
        # 1 h plus tard : le test 1 h est vérifié, BTC a pris 1 %
        j = previsions.mettre_a_jour(j, props, {"BTC": 101.0}, t0 + timedelta(hours=1, minutes=1))
        fini = j["terminees"][0]
        self.assertEqual(fini["horizon"], "1h")
        self.assertAlmostEqual(fini["reel_pct"], 0.8, places=3)
        self.assertTrue(fini["bon_sens"] and fini["dans_fourchette"])
        self.assertEqual(j["bilan"]["1h"]["tests"], 1)
        self.assertEqual(len(j["en_cours"]), len(previsions.DUREES_BOT))  # un nouveau test 1 h a été ouvert

    def test_rien_teste_quand_meme(self):
        from pulse import previsions
        t0 = datetime(2027, 1, 5, 10, tzinfo=timezone.utc)
        prop = {"symbole": "ETH", "prix": 50.0, "score": 55, "central_pct": -0.1, "bas_pct": -1.0, "haut_pct": 0.8, "cout_pct": 0.2}
        props = {h: {"conseil": [], "test": [prop]} for h in previsions.DUREES_BOT}
        j = previsions.mettre_a_jour({"en_cours": [], "terminees": [], "bilan": {}}, props, {"ETH": 50.0}, t0)
        j = previsions.mettre_a_jour(j, props, {"ETH": 49.9}, t0 + timedelta(hours=1, minutes=1))
        b = j["bilan"]["1h"]
        self.assertEqual((b["tests"], b["rien"], b["rien_raison_pct"]), (0, 1, 100))

    def test_top3(self):
        r = {"symbole": "SOL", "marche": "SOL-EUR", "prix": 100.0, "score": 80, "verdict": "ACHETER", "raisons": ["a"],
             "veto": [], "seuil_achat": 70, "scenarios": engine.scenarios(100.0, 80, {"atr_4h": 3.0, "atr_12h": 5.0, "atr_1d": 8.0}, 0.05, 0.02)}
        p = engine.top3([r])
        self.assertEqual(p["24h"]["conseil"][0]["symbole"], "SOL")
        self.assertTrue(p["5min"]["test"])


class Coherence(unittest.TestCase):
    def test_achat_bloque_si_gain_probable_negatif(self):
        c = {k: {"score": 1.2, "detail": "", "phrase": f"raison {k}"} for k in engine.POIDS}
        c["calendrier"]["veto"] = []
        # score ~80 mais frais lourds (1 % par ordre) face à un petit mouvement : pas d'achat
        d = engine.decider(actif(frais=1.0), c, "haussière", {"atr_4h": 3.0}, PARAMS)
        self.assertEqual(d["verdict"], "ATTENDRE")
        self.assertTrue(any("frais" in v for v in d["veto"]))

    def test_plus_proches(self):
        base = {"verdict": "ATTENDRE", "veto": [], "seuil_achat": 70, "couches": {
            "technique": {"nom": "Technique et tendance", "score": -1, "poids": 30}}}
        r = [dict(base, symbole="A", score=66), dict(base, symbole="B", score=55), dict(base, symbole="C", score=40)]
        p = engine.plus_proches(r)
        self.assertEqual([x["symbole"] for x in p], ["A", "B"])
        self.assertEqual(p[0]["manque"], 4)
