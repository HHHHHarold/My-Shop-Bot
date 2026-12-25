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

## Sur un serveur en ligne (toujours allumé)

C'est la version normale : le bot répond tout de suite sur Telegram et vérifie Vinted toutes les 5 minutes.

1. Loue un petit serveur Ubuntu (environ 4 € par mois) et connecte-toi dessus.
2. Colle cette ligne puis réponds aux deux questions (jeton et identifiant de chat) :
   ```
   curl -fsSL https://raw.githubusercontent.com/HHHHHarold/My-Shop-Bot/main/deploy/installer.sh | bash
   ```
3. Tu reçois « Bot Vinted démarré » sur Telegram. Pour mettre le bot à jour plus tard, relance la même ligne.

## Sur un Mac

Vinted bloque parfois les serveurs. Le bot peut alors tourner sur un Mac, avec sa connexion internet, tant que le Mac est allumé :

```
curl -fsSL https://raw.githubusercontent.com/HHHHHarold/My-Shop-Bot/main/deploy/installer-mac.sh | bash -s -- ADRESSE_DU_SERVEUR
```

La ligne vérifie d'abord que Vinted accepte le Mac, puis arrête le bot du serveur et reprend ses recherches (un seul bot à la fois par jeton Telegram). Pour le relancer plus tard : double-clic sur `lancer.command` dans le dossier `my-shop-bot`. Pour revenir au serveur : ferme le bot du Mac, puis relance l'installation du serveur.

### Parler au bot sur Telegram

| Message | Effet |
|---|---|
| `/cherche` | nouvelle recherche, le bot pose les questions (marque et modèle, taille, prix max, état, pour qui) |
| `/cherche Barbour Beaufort 50 max 80` | tout d'un coup ; ajoute `pour Louise` si besoin |
| `/liste` | tes recherches |
| `/stop 3` | supprime la recherche n° 3 |
| `/pause`, `/reprise` | coupe ou relance les alertes |
| `/maintenant` | vérifie Vinted tout de suite |

Juste après `/cherche`, le bot regarde Vinted et répond : les 3 meilleures annonces du moment, ou la raison pour laquelle il n'y a rien.

Une annonce n'est signalée que si tous les mots cherchés sont dans sa marque ou son titre, à la bonne taille, au bon état et sous ton prix maximum. Sans prix maximum, seules les vraies bonnes affaires passent.

Le type de vêtement est reconnu même avec une faute ou au pluriel. Si tu en donnes plusieurs (`t-shirt cardigan Universal Works`), le bot cherche l'un **ou** l'autre.

## Réglages

Ouvre `config.yaml` avec le Bloc-notes pour ajouter des marques, changer des tailles ou les seuils. Une annonce est signalée si elle est au moins 30 % sous le prix du marché estimé, ou si la marge de revente estimée atteint 30 €.

## Pour les curieux

| Fichier | Rôle |
|---|---|
| `bot/collecte.py` | lecture du catalogue public Vinted, pauses entre requêtes |
| `bot/scoring.py` | prix comparé à la médiane des annonces de la même marque, marge, offre conseillée |
| `bot/telegram.py` | message avec photo, prix, marge, offre et texte de négociation |
| `bot/db.py` | historique `vinted.db` (pas de doublons), recherches, pause |
| `bot/conversation.py` | dialogue Telegram (/cherche, /liste, /stop…) |
| `bot/requete.py` | comprend le texte d'une recherche (type de vêtement, fautes) |
| `bot/bilan.py` | messages de résultat après /cherche et /maintenant |
| `bot/serveur.py` | version toujours allumée pour le serveur |
| `deploy/installer.sh` | installation et mise à jour du serveur en une ligne |
