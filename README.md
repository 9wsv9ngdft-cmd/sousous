# Pulse 2027

Outil d'aide à la décision pour les cryptos en spot, sur 4 h ou 12 h. Il analyse le marché toutes les heures et affiche pour chaque crypto un verdict (ACHETER, VENDRE ou ATTENDRE), un score sur 100, trois raisons en français courant et le calcul du gain net après frais.

**Le bot ne passe aucun ordre.** Ce n'est pas un conseil en investissement et aucun gain n'est garanti.

## Ce qu'il analyse

Le score combine 8 couches, chacune notée de -2 à +2 :

| Couche | Poids | Source | Clé |
| --- | --- | --- | --- |
| Technique et tendance (moyenne 200 semaines, EMA, ADX, Ichimoku, MACD, RSI, OBV, VWAP, Bollinger, chandeliers, Fibonacci) | 30 | Bitvavo (secours : Kraken) | aucune |
| Dérivés (taux de financement, open interest) | 15 | Hyperliquid | aucune |
| Flux (offre de stablecoins) | 15 | DefiLlama | aucune |
| On-chain (capitaux DeFi du réseau, corrigés du prix) | 10 | DefiLlama | aucune |
| Sentiment (Fear & Greed) | 10 | Alternative.me | aucune |
| Macro (dollar, Nasdaq) | 10 | FRED | gratuite |
| Actualité (titres, alertes piratage ou retrait) | 5 | CryptoPanic | gratuite |
| Calendrier (décisions de la Fed, déblocages de jetons) | 5 | `evenements.json` | aucune |

Une couche sans données est ignorée : le score est recalculé sur les couches disponibles.

**Verdicts :** ACHETER à partir de 70 (80 pour les petites cryptos ou si la tendance de fond est baissière), VENDRE à 30 ou moins, ATTENDRE sinon.

**Veto (ATTENDRE forcé) :** objectif de gain inférieur à 3 fois le coût de l'aller-retour, écart acheteur-vendeur supérieur à 0,2 %, annonce de la Fed dans les 12 h, gros déblocage de jetons sous 30 jours, actualité grave, données insuffisantes.

**Frais :** calculés pour Bitvavo (0,05 % par ordre sur les paires USDC, 0,25 % sur les paires EUR). Change `plateforme` dans `config.json` pour comparer (`coinbase`, `kraken`, `trustwallet`).

## Voir les signaux sur iPhone et sur PC

1. Sur GitHub, ouvre le dépôt, puis **Settings → Pages**.
2. Dans **Build and deployment**, choisis **Deploy from a branch**, branche `main`, dossier `/docs`, puis **Save**.
3. Après une ou deux minutes, la page est en ligne à l'adresse `https://9wsv9ngdft-cmd.github.io/sousous/`.
4. Sur iPhone, ouvre ce lien dans Safari, puis **Partager → Sur l'écran d'accueil** pour l'avoir comme une appli.

Le scan tourne tout seul toutes les 15 minutes (GitHub peut le décaler de quelques minutes) (onglet **Actions**, workflow « Scan Pulse 2027 »). Pour le lancer tout de suite : **Actions → Scan Pulse 2027 → Run workflow**.

Tant que le premier scan n'a pas tourné, la page affiche des données de démonstration, signalées par un bandeau jaune.

## Onglet Bourse (actions, ETF, indices, or)

- 23 titres par défaut (indices CAC 40, S&P 500, Nasdaq 100, or ; ETF éligibles PEA ; grandes actions françaises, européennes et américaines), modifiables dans `config.json` (section `bourse`).
- Prix : Yahoo Finance, gratuit, souvent différé de 15 minutes et figé quand la Bourse est fermée. Analyse journalière et hebdomadaire, une fois par heure.
- Couches utilisées : technique, sentiment (VIX), macro (si clé FRED), actualités du titre (flux Yahoo Finance), calendrier de la Fed.
- Frais : choisis ton courtier dans l'onglet (XTB 0 € par ordre, Trade Republic 1 €, Interactive Brokers 3 €, grilles 2026 à vérifier, hors frais de change). Avec une petite mise, les frais fixes peuvent tout manger : l'appli l'affiche.
- Durées : 1 jour, 3 jours, 1 semaine, 1 mois, 3 mois, 6 mois, 1 an. Au-delà d'une semaine, l'estimation est grossière : le score technique y pèse deux fois moins.
- Un indice ne s'achète pas directement : le bot renvoie vers un ETF qui le suit.

## Actualités

Sans aucune clé, le bot lit les flux de CoinDesk, Cointelegraph, Decrypt et The Block, repère les titres de chaque crypto et les mots graves (piratage, retrait d'une plateforme, plainte…). Une clé CryptoPanic gratuite ajoute une source de plus.

## Onglets Test et Journal

- **Test (Prévisions)** : choisis ta mise et une durée (5 min, 1 h, 4 h, 12 h, 1 jour, 3 jours, 1 semaine). Le bot affiche tout de suite son estimation (« sur 4 h, entre −0,46 € et +0,43 €, le plus probable +0,01 € ») pour son top 3, ou dit qu'il ne mettrait rien et montre quand même ses prévisions « hors conseil ». En mode Expert, tu peux en plus suivre un test en vrai sur ton appareil.
- **Règle commune** : une crypto n'est en « Acheter » que si le gain probable après frais est positif ; le top 3 conseillé du Test applique exactement la même règle.
- **Journal** : à chaque scan, jour et nuit, le bot teste lui-même sa meilleure option pour 1 h, 4 h, 12 h, 1 jour, 3 jours et 1 semaine avec 10 € fictifs, puis note le résultat dans `docs/data/previsions.json`. Le bilan montre, par durée, le pourcentage de bon sens, le pourcentage de résultats dans la fourchette, et le gain réel comparé au gain prévu.
- **Mise à jour de l'appli** : la page se recharge seule quand une nouvelle version est publiée, et rafraîchit les signaux chaque fois que tu reviens dessus.

## Clés gratuites et alertes Telegram (facultatif)

Dans **Settings → Secrets and variables → Actions → New repository secret**, ajoute :

| Secret | Où l'obtenir | Active |
| --- | --- | --- |
| `FRED_KEY` | fredaccount.stlouisfed.org (gratuit) | couche Macro |
| `CRYPTOPANIC_KEY` | cryptopanic.com/developers/api (gratuit) | couche Actualité |
| `TELEGRAM_BOT_TOKEN` | @BotFather sur Telegram | alertes sur le téléphone |
| `TELEGRAM_CHAT_ID` | @userinfobot sur Telegram | alertes sur le téléphone |

Telegram n'envoie que les nouveaux ACHETER et VENDRE.

## Utilisation sur PC Windows

Python 3.10 ou plus récent suffit, sans aucune bibliothèque à installer.

- `lancer_demo.bat` : démonstration avec des données simulées.
- `lancer_scan.bat` : un scan réel, puis ouvre la page.
- `lancer_surveillance.bat` : scan toutes les 15 minutes tant que la fenêtre reste ouverte.

Pour voir la page en local après un scan : `python -m http.server 8000 --directory docs`, puis ouvre `http://localhost:8000`.

Les clés peuvent aussi se mettre dans `config.json` (section `cles`). Ne publie pas ce fichier avec tes clés dedans : préfère les secrets GitHub.

## Personnaliser

- `config.json` : plateforme, horizon (`4h` ou `12h`), nombre de cryptos, capital, risque par trade, seuils.
- `evenements.json` : déblocages de jetons (à recopier depuis CryptoRank ou Tokenomist) et chiffres macro à surveiller.

## Limites connues

- On-chain du bitcoin (flux vers les plateformes, MVRV) et flux des ETF : non inclus, car les sources fiables sont payantes (CryptoQuant Professional, Glassnode, CoinGlass).
- Les serveurs de GitHub sont aux États-Unis : si Bitvavo ou Hyperliquid refusent la connexion, le bot passe sur Kraken pour les prix et marque la couche Dérivés comme indisponible. La page indique les sources manquantes en bas.
- Les poids et seuils sont un point de départ. Il faut les tester sur l'historique avant de suivre un signal.

## Tests

```
python -m unittest discover tests
```
