"""Sources de données. Chaque fonction lève ErreurSource en cas d'échec :
le moteur marque alors la couche comme indisponible au lieu d'inventer une valeur.

Bougies : tuples (timestamp_ms, open, high, low, close, volume), du plus ancien au plus récent.
"""

import time
from datetime import datetime, timezone

from .http import ErreurSource, get_json, post_json

STABLECOINS = {"USDC", "USDT", "EURC", "EUROP", "EURCV", "USDCV", "DAI", "PYUSD", "FDUSD", "TUSD", "USDE",
               "USDG", "RLUSD", "EURQ", "USDQ", "EURI", "USD1", "EUR", "USD"}


# --------------------------------------------------------------------------- Bitvavo
class Bitvavo:
    nom = "Bitvavo"
    base = "https://api.bitvavo.com/v2"

    def __init__(self):
        self._marches = None

    def marches(self):
        if self._marches is None:
            self._marches = {m["market"]: m for m in get_json(f"{self.base}/markets")
                             if m.get("status") == "trading"}
        return self._marches

    def noms(self):
        try:
            return {x["symbol"]: x.get("name", "") for x in get_json(f"{self.base}/assets")}
        except ErreurSource:
            return {}

    def univers(self):
        """Liste des cryptos tradables contre l'euro, avec prix, volume et spread."""
        marches = self.marches()
        noms = self.noms()
        res = []
        for t in get_json(f"{self.base}/ticker/24h"):
            m = t.get("market", "")
            if not m.endswith("-EUR") or m not in marches:
                continue
            base = m.split("-")[0]
            if base in STABLECOINS:
                continue
            try:
                dernier = float(t["last"])
                ouverture = float(t.get("open") or 0)
                bid, ask = float(t.get("bid") or 0), float(t.get("ask") or 0)
                vol_eur = float(t.get("volumeQuote") or 0)
            except (TypeError, ValueError, KeyError):
                continue
            if dernier <= 0:
                continue
            res.append({
                "symbole": base, "nom": noms.get(base, ""), "marche": m, "prix": dernier, "volume_eur": vol_eur, "bid": bid, "ask": ask,
                "variation_24h": (dernier / ouverture - 1) * 100 if ouverture else None,
                "paire_usdc": f"{base}-USDC" in marches,
            })
        return res

    def bougies(self, marche, intervalle, limite=500):
        brut = get_json(f"{self.base}/{marche}/candles", {"interval": intervalle, "limit": limite})
        return [(int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5])) for b in reversed(brut)]

    def bougies_par_horizon(self, marche):
        from .indicators import agreger
        b4 = self.bougies(marche, "4h", 500)
        b12 = self.bougies(marche, "12h", 300)
        b1d = self.bougies(marche, "1d", 1440)
        return {"4h": b4, "12h": b12, "1d": b1d, "1w": agreger(b1d, 7)}


# --------------------------------------------------------------------------- Kraken (secours)
KRAKEN_ALIAS = {"XBT": "BTC", "XDG": "DOGE"}
NOMS_CONNUS = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "XRP": "XRP", "ADA": "Cardano", "DOGE": "Dogecoin",
               "LINK": "Chainlink", "AVAX": "Avalanche", "DOT": "Polkadot", "LTC": "Litecoin", "SUI": "Sui",
               "PEPE": "Pepe", "TRX": "Tron", "XLM": "Stellar", "UNI": "Uniswap", "NEAR": "Near", "HYPE": "Hyperliquid"}


class Kraken:
    nom = "Kraken"
    base = "https://api.kraken.com/0/public"

    def __init__(self):
        self._paires = None

    @staticmethod
    def _ok(rep):
        if rep.get("error"):
            raise ErreurSource(f"Kraken : {rep['error']}")
        return rep["result"]

    def paires(self):
        if self._paires is None:
            self._paires = self._ok(get_json(f"{self.base}/AssetPairs"))
        return self._paires

    def univers(self):
        paires = self.paires()
        eur = {}
        for cle, p in paires.items():
            ws = p.get("wsname", "")
            if not ws.endswith("/EUR") or p.get("status", "online") != "online":
                continue
            base = KRAKEN_ALIAS.get(ws.split("/")[0], ws.split("/")[0])
            if base not in STABLECOINS:
                eur[cle] = base
        tickers = self._ok(get_json(f"{self.base}/Ticker"))
        res = []
        for cle, base in eur.items():
            t = tickers.get(cle)
            if not t:
                continue
            dernier = float(t["c"][0])
            ouverture = float(t["o"])
            res.append({
                "symbole": base, "nom": NOMS_CONNUS.get(base, ""), "marche": cle, "prix": dernier, "volume_eur": float(t["v"][1]) * dernier,
                "bid": float(t["b"][0]), "ask": float(t["a"][0]),
                "variation_24h": (dernier / ouverture - 1) * 100 if ouverture else None,
                "paire_usdc": False,
            })
        return res

    def bougies(self, marche, minutes):
        res = self._ok(get_json(f"{self.base}/OHLC", {"pair": marche, "interval": minutes}))
        cle = next(k for k in res if k != "last")
        time.sleep(1.1)  # limite publique de Kraken
        return [(int(b[0]) * 1000, float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[6])) for b in res[cle]]

    def bougies_par_horizon(self, marche):
        from .indicators import agreger
        b4 = self.bougies(marche, 240)
        return {"4h": b4, "12h": agreger(b4, 3), "1d": self.bougies(marche, 1440), "1w": self.bougies(marche, 10080)}


# --------------------------------------------------------------------------- Dérivés : Hyperliquid
def financements_hyperliquid():
    """Taux de financement horaire et open interest des contrats perpétuels, par symbole."""
    meta, ctxs = post_json("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
    res = {}
    for actif, ctx in zip(meta["universe"], ctxs):
        nom = actif["name"]
        if nom.startswith("k"):  # kPEPE, kSHIB... : contrats par 1000 unités
            nom = nom[1:]
        try:
            res[nom] = {
                "financement_annuel_pct": float(ctx["funding"]) * 24 * 365 * 100,
                "open_interest_usd": float(ctx.get("openInterest") or 0) * float(ctx.get("markPx") or 0),
                "premium_pct": float(ctx.get("premium") or 0) * 100,
            }
        except (TypeError, ValueError, KeyError):
            continue
    return res


# --------------------------------------------------------------------------- Flux : stablecoins (DefiLlama)
def stablecoins_defillama():
    serie = get_json("https://stablecoins.llama.fi/stablecoincharts/all")
    valeurs = [float(p["totalCirculatingUSD"]["peggedUSD"]) for p in serie if p.get("totalCirculatingUSD")]
    if len(valeurs) < 31:
        raise ErreurSource("DefiLlama : historique trop court")
    return {
        "total_usd": valeurs[-1],
        "variation_7j_pct": (valeurs[-1] / valeurs[-8] - 1) * 100,
        "variation_30j_pct": (valeurs[-1] / valeurs[-31] - 1) * 100,
    }


# Chaîne DefiLlama correspondant à la crypto « native » de chaque réseau
CHAINES = {
    "ETH": "Ethereum", "SOL": "Solana", "BNB": "BSC", "AVAX": "Avalanche", "TRX": "Tron", "SUI": "Sui",
    "ADA": "Cardano", "NEAR": "Near", "APT": "Aptos", "ARB": "Arbitrum", "OP": "OP Mainnet", "POL": "Polygon",
    "TON": "TON", "SEI": "Sei", "INJ": "Injective", "HBAR": "Hedera", "ALGO": "Algorand", "FTM": "Fantom",
    "S": "Sonic", "XLM": "Stellar", "DOT": "Polkadot", "ATOM": "CosmosHub", "KAS": "Kaspa", "HYPE": "Hyperliquid L1",
    "BERA": "Berachain", "STX": "Stacks", "MNT": "Mantle", "CRO": "Cronos", "XRP": "XRPL",
}


def tvl_chaine(chaine):
    """Variation sur 30 jours de la valeur bloquée (TVL) d'une chaîne, en %."""
    serie = get_json(f"https://api.llama.fi/v2/historicalChainTvl/{chaine.replace(' ', '%20')}")
    if len(serie) < 31:
        raise ErreurSource(f"DefiLlama : TVL {chaine} trop courte")
    return (float(serie[-1]["tvl"]) / float(serie[-31]["tvl"]) - 1) * 100


# --------------------------------------------------------------------------- Sentiment
def fear_greed():
    d = get_json("https://api.alternative.me/fng/", {"limit": 2})["data"]
    return {"valeur": int(d[0]["value"]), "libelle": d[0]["value_classification"], "veille": int(d[1]["value"])}


# --------------------------------------------------------------------------- Actualité (clé gratuite)
MOTS_GRAVES = ("hack", "exploit", "drain", "stolen", "piratage", "delist", "halt", "insolven", "bankrupt",
               "lawsuit", "sues", "charged", "fraud", "rug", "outage", "depeg", "suspend")


def actualites_cryptopanic(cle, symboles, url="https://cryptopanic.com/api/developer/v2/posts/"):
    """Dernières actualités par symbole : titres, votes s'ils existent, alerte si mot grave."""
    res = {s: {"titres": [], "positif": 0, "negatif": 0, "grave": None} for s in symboles}
    for i in range(0, len(symboles), 10):
        lot = symboles[i:i + 10]
        rep = get_json(url, {"auth_token": cle, "currencies": ",".join(lot), "public": "true"})
        for post in rep.get("results", []):
            titre = post.get("title", "")
            codes = [c.get("code") for c in (post.get("currencies") or post.get("instruments") or [])]
            votes = post.get("votes") or {}
            for code in codes:
                if code not in res:
                    continue
                r = res[code]
                if len(r["titres"]) < 5:
                    r["titres"].append(titre)
                r["positif"] += int(votes.get("positive", 0) or 0)
                r["negatif"] += int(votes.get("negative", 0) or 0)
                if r["grave"] is None and any(m in titre.lower() for m in MOTS_GRAVES):
                    r["grave"] = titre
    return res


# --------------------------------------------------------------------------- Macro (clé FRED gratuite)
def _fred(cle, serie, n=40):
    obs = get_json("https://api.stlouisfed.org/fred/series/observations",
                   {"series_id": serie, "api_key": cle, "file_type": "json", "sort_order": "desc", "limit": n})
    vals = [float(o["value"]) for o in obs["observations"] if o["value"] not in (".", "")]
    if len(vals) < 21:
        raise ErreurSource(f"FRED {serie} : trop peu de valeurs")
    return vals  # du plus récent au plus ancien


def macro_fred(cle):
    dollar = _fred(cle, "DTWEXBGS")
    nasdaq = _fred(cle, "NASDAQCOM")
    return {
        "dollar_20j_pct": (dollar[0] / dollar[20] - 1) * 100,
        "nasdaq_20j_pct": (nasdaq[0] / nasdaq[20] - 1) * 100,
    }


# --------------------------------------------------------------------------- Alertes Telegram
def envoyer_telegram(jeton, chat_id, texte):
    from .http import _requete
    _requete(f"https://api.telegram.org/bot{jeton}/sendMessage",
             data={"chat_id": chat_id, "text": texte, "disable_web_page_preview": True})


def maintenant():
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- Actualités sans clé (flux RSS)
import re
import urllib.request
import xml.etree.ElementTree as ET

FLUX_CRYPTO = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    "https://www.theblock.co/rss.xml",
]
NAVIGATEUR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/131.0 Safari/537.36", "Accept": "*/*"}
MOTS_POSITIFS = ("surge", "soar", "rally", "jump", "record high", "all-time high", "approval", "approved", "upgrade",
                 "partnership", "adopt", "inflow", "beats", "raises guidance", "bullish")
MOTS_NEGATIFS = ("plunge", "crash", "tumble", "slump", "sell-off", "selloff", "outflow", "downgrade", "warning",
                 "bearish", "misses", "cuts guidance", "probe", "investigation")


def lire_rss(url, timeout=15):
    """Renvoie la liste des titres (et dates) d'un flux RSS ou Atom."""
    try:
        req = urllib.request.Request(url, headers=NAVIGATEUR)
        with urllib.request.urlopen(req, timeout=timeout) as rep:
            racine = ET.fromstring(rep.read())
    except Exception as e:  # noqa: BLE001 - un flux en panne ne doit rien casser
        raise ErreurSource(f"flux {url.split('/')[2]} : {e}")
    titres = []
    for item in racine.iter():
        if item.tag.endswith("item") or item.tag.endswith("entry"):
            t = next((c.text for c in item if c.tag.endswith("title") and c.text), None)
            if t:
                titres.append(t.strip())
    return titres


def _ton(titre):
    bas = titre.lower()
    p = sum(m in bas for m in MOTS_POSITIFS)
    n = sum(m in bas for m in MOTS_NEGATIFS)
    return p, n


def actualites_rss(actifs, flux=FLUX_CRYPTO, erreurs=None):
    """Associe les titres des flux aux cryptos (symbole en majuscules ou nom), avec ton et alerte grave."""
    titres = []
    for url in flux:
        try:
            titres += lire_rss(url)
        except ErreurSource as e:
            if erreurs is not None:
                erreurs.append(str(e))
    if not titres:
        raise ErreurSource("aucun flux d'actualités joignable")
    res = {}
    for a in actifs:
        motifs = []
        if len(a["symbole"]) >= 3:
            motifs.append(re.compile(rf"(?<![A-Za-z0-9$]){re.escape(a['symbole'])}(?![A-Za-z0-9])"))
        nom = (a.get("nom") or "").strip()
        if len(nom) >= 4 and nom.upper() != a["symbole"]:
            motifs.append(re.compile(rf"\b{re.escape(nom)}\b"))
        r = {"titres": [], "positif": 0, "negatif": 0, "grave": None}
        for t in titres:
            if any(m.search(t) for m in motifs):
                if len(r["titres"]) < 5:
                    r["titres"].append(t)
                p, n = _ton(t)
                r["positif"] += p
                r["negatif"] += n
                if r["grave"] is None and any(m in t.lower() for m in MOTS_GRAVES):
                    r["grave"] = t
        res[a["symbole"]] = r
    return res, len(titres)


def fusionner_actualites(a, b):
    """Combine deux dictionnaires {symbole: actualités}."""
    if a is None:
        return b
    if b is None:
        return a
    res = {}
    for s in set(a) | set(b):
        x, y = a.get(s) or {}, b.get(s) or {}
        res[s] = {"titres": (x.get("titres", []) + y.get("titres", []))[:5],
                  "positif": x.get("positif", 0) + y.get("positif", 0),
                  "negatif": x.get("negatif", 0) + y.get("negatif", 0),
                  "grave": x.get("grave") or y.get("grave")}
    return res


# --------------------------------------------------------------------------- Bourse : Yahoo Finance
def yahoo_bougies(ticker, intervalle="1d", periode="5y"):
    """Bougies (t, o, h, l, c, v) et métadonnées d'un titre, d'un ETF ou d'un indice."""
    import urllib.parse
    rep = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}",
                   {"interval": intervalle, "range": periode, "includePrePost": "false"}, headers=NAVIGATEUR)
    res = (rep.get("chart") or {}).get("result")
    if not res:
        raise ErreurSource(f"Yahoo {ticker} : pas de données")
    r = res[0]
    q = r["indicators"]["quote"][0]
    bougies = []
    for i, t in enumerate(r.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        bougies.append((t * 1000, float(o), float(h), float(l), float(c), float(q["volume"][i] or 0)))
    if not bougies:
        raise ErreurSource(f"Yahoo {ticker} : série vide")
    return bougies, r.get("meta", {})


def yahoo_actualites(ticker, nom=""):
    """Titres Yahoo Finance d'une action, en ne gardant que ceux qui citent l'entreprise
    (le flux mélange parfois des articles sans rapport)."""
    tous = lire_rss(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US")
    mots = {m for m in re.split(r"[\s()'’]+", nom) if len(m) >= 3} | {ticker.split(".")[0]}
    motifs = [re.compile(rf"(?<![A-Za-z]){re.escape(m)}(?![A-Za-z])", re.I) for m in mots]
    titres = [t for t in tous if any(m.search(t) for m in motifs)]
    r = {"titres": titres[:5], "positif": 0, "negatif": 0, "grave": None}
    for t in titres[:15]:
        p, n = _ton(t)
        r["positif"] += p
        r["negatif"] += n
        if r["grave"] is None and any(m in t.lower() for m in ("fraud", "bankrupt", "investigation", "halted", "recall", "sues", "charged")):
            r["grave"] = t
    return r
