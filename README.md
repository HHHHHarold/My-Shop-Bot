# My Shop Bot

Bot d'aide à l'achat sur Vinted. Il lit les nouvelles annonces, repère celles qui valent le coup et les envoie sur Telegram. **Il ne fait jamais d'achat, d'offre ni de message sur Vinted** : c'est toi qui décides et qui agis.

Les conditions de Vinted interdisent la lecture automatique de ses annonces : Vinted peut bloquer la connexion qui fait tourner le bot. Il n'utilise pas ton compte Vinted.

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

La ligne vérifie d'abord que Vinted accepte le Mac, puis arrête le bot du serveur et reprend ses recherches (un seul bot à la fois par jeton Telegram). Pour revenir au serveur : ferme le bot du Mac, puis relance l'installation du serveur.

- **Lancer le bot** : double-clic sur `lancer.command` dans le dossier `my-shop-bot`.
- **Mettre à jour** : dans Telegram, « Aide » puis « Mettre à jour le bot ». Le bot installe aussi la dernière version à chaque lancement. Tes recherches, tes favoris et `config.yaml` sont gardés.

### Parler au bot sur Telegram

Tout se fait avec les boutons du menu, en bas de l'écran : nouvelle recherche, mes recherches, mes favoris, vérifier maintenant, pause, aide.

Sous chaque annonce :

| Bouton | Effet |
|---|---|
| Intéressé | garde l'annonce en favori, donne le lien et un message d'offre à copier |
| Ignorer | ne montre plus l'annonce, même remise en ligne ; si tu donnes une raison (trop cher, pas mon style, trop usé, ce vendeur), le bot en fait une règle, que « Annuler » retire |
| Moins cher | trois offres (- 10, 20 et 30 %), avec le message à copier |
| Autre taille | cherche la même chose dans une autre taille, et propose de la surveiller |

On peut aussi écrire directement `Barbour Beaufort 50 max 80`, ou utiliser `/cherche`, `/liste`, `/favoris`, `/maintenant`, `/pause`, `/reprise`.

« Vérifier maintenant » montre les 3 meilleures affaires du moment, même déjà envoyées. Dans chaque recherche, « Voir les bonnes affaires » et « Voir les autres annonces » montrent le reste. Les alertes automatiques ne concernent que les nouveautés.

Juste après une nouvelle recherche, le bot regarde Vinted, envoie les bonnes affaires et dit combien il a trouvé d'annonces.

Une annonce n'est signalée que si c'est une **bonne affaire** : au moins 30 % sous le prix habituel, ou 20 % avec une marge de revente estimée à 30 € ou plus. Elle doit aussi contenir tous les mots cherchés, être à la bonne taille, au bon état et sous ton prix maximum. Être sous le prix maximum ne suffit jamais.

### Prix habituel

C'est le prix médian d'annonces de la même marque et du même type d'article, ou du même modèle quand ses prix sont plus homogènes. Le bot n'en donne un que s'il est fiable :

- au moins 8 annonces semblables (5 pour un modèle précis, ou si leurs prix sont très proches), et pas plus de 2 par vendeur ;
- un article porté n'est jamais comparé à du neuf, ni une taille adulte à une taille enfant ;
- les lots, les articles à réparer ou pour pièces et les répliques annoncées ne comptent pas, et ne sont jamais proposés comme bonnes affaires ;
- les prix aberrants (3 fois au-dessus ou au-dessous du prix médian) sont retirés ;
- si les prix restent trop éloignés les uns des autres, il n'y a pas de prix habituel.

Sans prix habituel, pas d'alerte. Ces annonces restent visibles avec « Voir les autres annonces ».

Le type de vêtement est reconnu même avec une faute ou au pluriel. Si tu en donnes plusieurs (`t-shirt cardigan Universal Works`), le bot cherche l'un **ou** l'autre.

### Anti-arnaques

Activé par défaut, réglable avec « Anti-arnaques ». Chaque indice vaut des points ; à partir de 3, l'annonce est écartée, en dessous elle est montrée avec un avertissement.

| Points | Indice |
|---|---|
| 3 | contact ou paiement hors de Vinted (téléphone, e-mail, WhatsApp, PayPal, virement…) |
| 3 | contrefaçon ou réplique annoncée |
| 3 | vendu pour pièces |
| 3 | moins de 3 étoiles, avec au moins 3 avis |
| 2 | de 3 à 4 étoiles, avec au moins 3 avis |
| 2 | aucun avis |
| 2 | article à réparer |
| 2 | photos d'illustration, du site ou générées, quand l'annonce le dit |
| 2 | même article en ligne au moins 3 fois, chez un vendeur de moins de 5 avis |
| 1 | une seule photo |
| 1 | description de moins de 15 lettres |
| 1 | remise en main propre uniquement |

Un prix bas n'est jamais un indice. Les trois derniers indices ne comptent plus dès qu'un vendeur a 5 avis. « Pas de paiement hors Vinted » ne compte évidemment pas. Le bot n'utilise pas d'IA et ne reconnaît pas une photo générée que l'annonce ne signale pas.

## Réglages

Ouvre `config.yaml` avec le Bloc-notes pour ajouter des marques, changer des tailles ou les seuils. 

## Site « Ma Veille »

Le bot peut aussi alimenter le site, avec les mêmes règles que sur Telegram. Ajoute deux lignes dans `.env`, puis relance le bot :

```
SITE_URL=https://adresse-du-site
CLE_BOT=la-meme-cle-que-le-secret-CLE_BOT-du-site
```

La clé fait au moins 24 caractères et ne se partage jamais. À chaque passage, le bot lit les recherches des utilisateurs du site et y dépose leurs bonnes affaires. Une recherche lancée sur le site montre ses résultats au fur et à mesure. Entre deux passages, le bot regarde toutes les 15 secondes si quelqu'un attend une réponse. Au démarrage, il dit sur Telegram si le site est bien relié. Au premier lancement avec le site, les alertes Telegram se mettent en pause : le bouton « Relancer les alertes » les remet. Les recherches et favoris du site et ceux de Telegram restent séparés. Sans ces deux lignes, rien ne change.

## Pour les curieux

| Fichier | Rôle |
|---|---|
| `bot/collecte.py` | lecture du catalogue public Vinted, pauses entre requêtes |
| `bot/marche.py` | choisit les annonces comparables : même marque, même type d'article, même modèle si possible |
| `bot/confiance.py` | anti-arnaques : indices et points |
| `bot/scoring.py` | prix comparé à la médiane des annonces comparables, marge, offre conseillée |
| `bot/montage.py` | réunit jusqu'à 4 photos en une image |
| `bot/telegram.py` | envoi des messages, texte d'une alerte |
| `bot/db.py` | base `vinted.db` : annonces vues, favoris, recherches, pause |
| `bot/conversation.py` | dialogue Telegram : messages et boutons |
| `bot/claviers.py` | mise en page des boutons |
| `bot/apprentissage.py` | règles retenues quand tu ignores une annonce |
| `bot/requete.py` | comprend le texte d'une recherche (type de vêtement, fautes) |
| `bot/bilan.py` | messages de résultat après /cherche et /maintenant |
| `bot/site.py` | liaison avec le site « Ma Veille » |
| `bot/serveur.py` | version toujours allumée pour le serveur |
| `deploy/lancer-mac.sh` | lancement et mise à jour sur Mac |
| `deploy/installer.sh` | installation et mise à jour du serveur en une ligne |
