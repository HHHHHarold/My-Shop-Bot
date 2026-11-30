# My Shop Bot

Bot d'aide à l'achat sur Vinted. Il lit les nouvelles annonces, repère celles qui valent le coup et les envoie sur Telegram. **Il ne fait jamais d'achat, d'offre ni de message sur Vinted** : c'est toi qui décides et qui agis.

## Première installation sur Windows (environ 20 minutes, une seule fois)

**1. Installer Python (5 min)**
Va sur https://www.python.org/downloads/ et clique sur « Download Python ». Lance le fichier. Sur le premier écran, **coche « Add python.exe to PATH »**, puis « Install Now ».

**2. Télécharger le code (2 min)**
Sur la page GitHub du dépôt, bouton vert « Code », puis « Download ZIP ». Fais clic droit sur le fichier téléchargé, « Extraire tout », et place le dossier dans `Documents`. Renomme-le `my-shop-bot`.

**3. Créer ton bot Telegram (5 min)**
- Dans Telegram, cherche **@BotFather**, envoie `/newbot`, choisis un nom puis un identifiant finissant par `bot`.
- BotFather répond avec un **jeton** (une longue ligne du type `123456:ABC...`). Garde-le pour toi.
- Ouvre la conversation avec ton nouveau bot et envoie-lui « bonjour ».
- Dans ton navigateur, ouvre `https://api.telegram.org/botTONJETON/getUpdates` en remplaçant `TONJETON` par ton jeton. Repère `"chat":{"id":` suivi d'un nombre : c'est ton **identifiant de chat**.

**4. Ouvrir le terminal dans le dossier (1 min)**
Ouvre le dossier `Documents\my-shop-bot`, fais clic droit dans un espace vide, puis « Ouvrir dans le terminal ».

**5. Installer et configurer (5 min)**
Tape ces lignes une par une dans le terminal, avec Entrée après chacune :

```
py -m pip install -r requirements.txt
copy .env.example .env
notepad .env
```

Le Bloc-notes s'ouvre. Colle ton jeton après `TELEGRAM_BOT_TOKEN=` et ton identifiant après `TELEGRAM_CHAT_ID=`, sans espace. Enregistre (Ctrl+S) et ferme. Ce fichier reste sur ton ordinateur, il n'est jamais envoyé sur GitHub.

## Lancer le bot

Toujours depuis le terminal ouvert dans le dossier :

```
py -m bot.main --limite 1 --essai
```
Fait une seule recherche et affiche les bonnes affaires dans le terminal, sans rien envoyer.

```
py -m bot.main --limite 1
```
Même chose, mais envoie les alertes sur Telegram.

```
py -m bot.main
```
Lance toutes les recherches (une pause de quelques secondes entre chacune, compte quelques minutes).

Si rien ne s'affiche, c'est simplement qu'aucune annonce n'était assez intéressante : relance plus tard ou ajuste les seuils dans `config.yaml`.

## En ligne avec GitHub Actions (sans ordinateur allumé)

Le fichier `.github/workflows/bot.yml` lance le bot toutes les 30 minutes sur les machines de GitHub.

1. Sur la page du dépôt : **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
2. Crée `TELEGRAM_BOT_TOKEN` (ton jeton) puis `TELEGRAM_CHAT_ID` (ton identifiant de chat).
3. Onglet **Actions** → **Bot Vinted** → **Run workflow**, choisis `test` pour recevoir un message de test, puis `normal` pour une vraie recherche.

## Réglages

Ouvre `config.yaml` avec le Bloc-notes pour ajouter des marques, changer des tailles ou les seuils. Une annonce est signalée si elle est au moins 30 % sous le prix du marché estimé, ou si la marge de revente estimée atteint 30 €.

## Pour les curieux

| Fichier | Rôle |
|---|---|
| `bot/collecte.py` | lecture du catalogue public Vinted, pauses entre requêtes |
| `bot/scoring.py` | prix comparé à la médiane des annonces de la même marque, marge, offre conseillée |
| `bot/telegram.py` | message avec photo, prix, marge, offre et texte de négociation |
| `bot/db.py` | historique `vinted.db`, aucune annonce envoyée deux fois |
