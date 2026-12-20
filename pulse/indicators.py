"""Indicateurs techniques en Python pur.

Toutes les fonctions prennent des listes du plus ancien au plus récent et
renvoient une liste de même longueur (None tant que l'indicateur n'est pas
calculable), sauf mention contraire.
"""

import math


def sma(valeurs, n):
    res = [None] * len(valeurs)
    somme = 0.0
    for i, v in enumerate(valeurs):
        somme += v
        if i >= n:
            somme -= valeurs[i - n]
        if i >= n - 1:
            res[i] = somme / n
    return res


def ema(valeurs, n):
    res = [None] * len(valeurs)
    if len(valeurs) < n:
        return res
    k = 2 / (n + 1)
    prec = sum(valeurs[:n]) / n
    res[n - 1] = prec
    for i in range(n, len(valeurs)):
        prec = valeurs[i] * k + prec * (1 - k)
        res[i] = prec
    return res


def _wilder(valeurs, n):
    """Moyenne lissée de Wilder (RSI, ATR, ADX)."""
    res = [None] * len(valeurs)
    if len(valeurs) < n:
        return res
    prec = sum(valeurs[:n]) / n
    res[n - 1] = prec
    for i in range(n, len(valeurs)):
        prec = (prec * (n - 1) + valeurs[i]) / n
        res[i] = prec
    return res


def rsi(closes, n=14):
    res = [None] * len(closes)
    if len(closes) <= n:
        return res
    gains, pertes = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        pertes.append(max(-d, 0.0))
    mg, mp = _wilder(gains, n), _wilder(pertes, n)
    for i in range(len(gains)):
        if mg[i] is None:
            continue
        if mp[i] == 0:
            res[i + 1] = 100.0
        else:
            rs = mg[i] / mp[i]
            res[i + 1] = 100 - 100 / (1 + rs)
    return res


def macd(closes, rapide=12, lente=26, signal=9):
    er, el = ema(closes, rapide), ema(closes, lente)
    ligne = [a - b if a is not None and b is not None else None for a, b in zip(er, el)]
    debut = next((i for i, v in enumerate(ligne) if v is not None), None)
    sig = [None] * len(closes)
    if debut is not None:
        s = ema(ligne[debut:], signal)
        sig[debut:] = s
    hist = [a - b if a is not None and b is not None else None for a, b in zip(ligne, sig)]
    return ligne, sig, hist


def true_range(highs, lows, closes):
    tr = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    return tr


def atr(highs, lows, closes, n=14):
    return _wilder(true_range(highs, lows, closes), n)


def adx(highs, lows, closes, n=14):
    """Renvoie (adx, +DI, -DI)."""
    longueur = len(closes)
    vide = [None] * longueur
    if longueur < 2 * n + 1:
        return vide, vide, vide
    pdm, mdm = [0.0], [0.0]
    for i in range(1, longueur):
        haut = highs[i] - highs[i - 1]
        bas = lows[i - 1] - lows[i]
        pdm.append(haut if haut > bas and haut > 0 else 0.0)
        mdm.append(bas if bas > haut and bas > 0 else 0.0)
    tr = true_range(highs, lows, closes)
    atr_s, pdm_s, mdm_s = _wilder(tr, n), _wilder(pdm, n), _wilder(mdm, n)
    pdi, mdi, dx = [None] * longueur, [None] * longueur, [None] * longueur
    for i in range(longueur):
        if atr_s[i]:
            pdi[i] = 100 * pdm_s[i] / atr_s[i]
            mdi[i] = 100 * mdm_s[i] / atr_s[i]
            somme = pdi[i] + mdi[i]
            dx[i] = 100 * abs(pdi[i] - mdi[i]) / somme if somme else 0.0
    debut = next(i for i, v in enumerate(dx) if v is not None)
    adx_l = [None] * longueur
    lisse = _wilder(dx[debut:], n)
    adx_l[debut:] = lisse
    return adx_l, pdi, mdi


def bollinger(closes, n=20, k=2.0):
    """Renvoie (milieu, haut, bas, largeur relative)."""
    mil = sma(closes, n)
    haut, bas, larg = [None] * len(closes), [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        fen = closes[i - n + 1:i + 1]
        m = mil[i]
        ec = math.sqrt(sum((x - m) ** 2 for x in fen) / n)
        haut[i], bas[i] = m + k * ec, m - k * ec
        larg[i] = (haut[i] - bas[i]) / m if m else None
    return mil, haut, bas, larg


def obv(closes, volumes):
    res = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            res.append(res[-1] + volumes[i])
        elif closes[i] < closes[i - 1]:
            res.append(res[-1] - volumes[i])
        else:
            res.append(res[-1])
    return res


def vwap(highs, lows, closes, volumes, n=30):
    """VWAP glissant sur n bougies."""
    res = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        pv = sum((highs[j] + lows[j] + closes[j]) / 3 * volumes[j] for j in range(i - n + 1, i + 1))
        v = sum(volumes[i - n + 1:i + 1])
        res[i] = pv / v if v else None
    return res


def ichimoku_nuage(highs, lows, decalage=26):
    """Renvoie (senkou A, senkou B) applicables à la dernière bougie."""
    def milieu(fin, n):
        if fin - n < 0:
            return None
        return (max(highs[fin - n:fin]) + min(lows[fin - n:fin])) / 2

    fin = len(highs) - decalage
    tenkan, kijun, b = milieu(fin, 9), milieu(fin, 26), milieu(fin, 52)
    if tenkan is None or kijun is None or b is None:
        return None, None
    return (tenkan + kijun) / 2, b


def fibonacci(highs, lows, n=90):
    """Niveaux de retracement sur les n dernières bougies."""
    h, l = max(highs[-n:]), min(lows[-n:])
    return {"38,2 %": h - 0.382 * (h - l), "50 %": h - 0.5 * (h - l), "61,8 %": h - 0.618 * (h - l), "haut": h, "bas": l}


def pente(valeurs, n):
    """Variation relative entre la valeur d'il y a n points et la dernière."""
    v = [x for x in valeurs if x is not None]
    if len(v) <= n or v[-n - 1] == 0:
        return None
    return (v[-1] - v[-n - 1]) / abs(v[-n - 1])


def chandeliers(o, h, l, c):
    """Détecte quelques figures sur les deux dernières bougies. Renvoie (nom, sens) ou None."""
    if len(c) < 2:
        return None
    o1, h1, l1, c1 = o[-1], h[-1], l[-1], c[-1]
    o0, c0 = o[-2], c[-2]
    corps = abs(c1 - o1)
    amplitude = h1 - l1
    if amplitude <= 0:
        return None
    meche_basse = min(o1, c1) - l1
    meche_haute = h1 - max(o1, c1)
    if c0 < o0 and c1 > o1 and c1 >= o0 and o1 <= c0:
        return ("Avalement haussier", 1)
    if c0 > o0 and c1 < o1 and c1 <= o0 and o1 >= c0:
        return ("Avalement baissier", -1)
    if corps <= 0.1 * amplitude:
        return ("Doji (indécision)", 0)
    if meche_basse >= 2 * corps and meche_haute <= corps:
        return ("Marteau", 1)
    if meche_haute >= 2 * corps and meche_basse <= corps:
        return ("Étoile filante", -1)
    return None


def agreger(bougies, facteur):
    """Regroupe des bougies (t, o, h, l, c, v) par paquets de `facteur` (ex. 4h -> 12h)."""
    res = []
    depart = len(bougies) % facteur
    for i in range(depart, len(bougies), facteur):
        paquet = bougies[i:i + facteur]
        if len(paquet) < facteur:
            break
        res.append((paquet[0][0], paquet[0][1], max(b[2] for b in paquet), min(b[3] for b in paquet),
                    paquet[-1][4], sum(b[5] for b in paquet)))
    return res
