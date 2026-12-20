"""Petites fonctions HTTP sans dépendance externe (bibliothèque standard uniquement)."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "Pulse2027/1.0 (+https://github.com/9wsv9ngdft-cmd/sousous)"


class ErreurSource(Exception):
    """Une source de données n'a pas répondu correctement."""


def _requete(url, data=None, headers=None, timeout=20, essais=3):
    entetes = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        entetes.update(headers)
    corps = None
    if data is not None:
        corps = json.dumps(data).encode("utf-8")
        entetes["Content-Type"] = "application/json"
    derniere = None
    for essai in range(essais):
        try:
            req = urllib.request.Request(url, data=corps, headers=entetes)
            with urllib.request.urlopen(req, timeout=timeout) as rep:
                return json.loads(rep.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            derniere = e
            # 4xx autre que 429 : inutile de réessayer
            if 400 <= e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
            derniere = e
        time.sleep(1.5 * (essai + 1))
    raise ErreurSource(f"{url.split('?')[0]} : {derniere}")


def get_json(url, params=None, headers=None, timeout=20):
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    return _requete(url, headers=headers, timeout=timeout)


def post_json(url, data, headers=None, timeout=20):
    return _requete(url, data=data, headers=headers, timeout=timeout)
