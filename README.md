# My Shop Bot

Bot d'aide à l'achat sur Vinted. Il lit les nouvelles annonces, repère celles qui valent le coup et les envoie sur Telegram. **Il ne fait jamais d'achat, d'offre ni de message sur Vinted** : c'est toi qui décides et qui agis.

## Installation

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # puis remplis TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID
```

- Jeton : crée un bot avec @BotFather sur Telegram.
- Identifiant de chat : envoie un message à ton bot, puis ouvre `https://api.telegram.org/bot<TON_JETON>/getUpdates` et relève `chat.id`.

Le fichier `.env` est ignoré par git : ne mets jamais ton jeton ailleurs.

## Lancement

```bash
python -m bot.main --limite 1 --essai   # 1 recherche, affiche les alertes sans rien envoyer
python -m bot.main --limite 1           # 1 recherche, envoie sur Telegram
python -m bot.main                      # toutes les recherches de config.yaml
pytest                                  # tests du scoring
```

## Fonctionnement

| Module | Rôle |
|---|---|
| `config.yaml` | profils, marques, tailles, seuils (à modifier librement) |
| `bot/collecte.py` | lecture du catalogue public Vinted, pauses entre requêtes |
| `bot/scoring.py` | prix comparé à la médiane des annonces de la même marque, marge, offre conseillée |
| `bot/telegram.py` | message avec photo, prix, marge, offre et texte de négociation |
| `bot/db.py` | historique SQLite (`vinted.db`), aucune annonce envoyée deux fois |

Une annonce est signalée si elle est au moins 30 % sous le prix du marché estimé, ou si la marge de revente estimée atteint 30 €.
