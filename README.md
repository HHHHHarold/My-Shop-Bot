# My Shop Bot

Bot d'aide à l'achat sur Vinted. Il dit quelles annonces valent le coup, explique pourquoi et te laisse décider. **Il ne fait jamais d'achat, d'offre ni de message sur Vinted.**

Il a deux façons de travailler :

- **Le radar** analyse les annonces que tu saisis ou importes. Il calcule le coût complet, la revente prudente et la marge, puis répond Alerte, À vérifier ou Rejet. Il ne lit jamais Vinted. Voir [Radar](#radar).
- **La lecture automatique de Vinted** surveille tes recherches Telegram. Elle est **coupée par défaut**, car les conditions de Vinted l'interdisent. Tu peux la rallumer dans Telegram : « Aide », puis « Lecture de Vinted ». Les deux ne sont pas reliés : une annonce lue sur Vinted n'entre pas dans le radar.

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

## Radar

### L'essayer sans rien risquer

Sur le Mac, double-clique sur `demo-radar.command` dans le dossier `my-shop-bot`. La démo marche sans internet, avec des annonces, des ventes et un artiste inventés, dans une base à part.

Depuis un clone du dépôt, avec Python 3.12 (internet ne sert qu'à l'installation) :

```
git clone https://github.com/HHHHHarold/My-Shop-Bot.git
cd My-Shop-Bot
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m bot.radar demo
.venv/bin/python -m bot.radar lancer --demo
```

`demo` affiche quatre décisions dans le terminal. `lancer --demo` ouvre la même chose sur la page http://127.0.0.1:8321. Sur Windows, remplace `.venv/bin/python` par `.venv\Scripts\python`.

| Annonce fictive | Décision | Chiffres |
|---|---|---|
| Barbour Bedale marine M, 50 € | **Alerte** | coût 60 €, P25 de 9 ventes 102 €, revente nette 100 €, marge 40 € (66,7 %), confiance haute |
| Vase signé, 60 € | **Alerte** | coût 72 €, P25 de 5 ventes 158 €, revente nette 130,20 €, marge 58,20 € (80,8 %), confiance moyenne |
| Barbour Bedale olive, 45 € | **Rejet** | variante « olive », attendu « marine » : rejetée avant tout calcul de cote |
| Vase « dans le goût de », 40 € | **À vérifier** | l'auteur n'est pas confirmé, et 2 ventes comparables au lieu de 4 |

### S'en servir pour de vrai

Le radar démarre avec le bot. Sur l'ordinateur où tourne le bot, ouvre http://127.0.0.1:8321 (aucun autre appareil n'y a accès).

1. **Profils** : crée un profil, ou pars d'une de tes recherches Telegram. Remplis tes frais de revente, puis touche « Activer ». Les profils d'exemple restent inactifs tant que tu ne les actives pas.
2. **Ventes** : ajoute au moins 4 articles semblables **vraiment vendus**, 8 pour une confiance haute.
3. **Ajouter** : colle le lien et recopie la fiche. Le lien sert à lire le numéro de l'annonce et à afficher « Ouvrir la fiche ». La page n'est jamais visitée par le radar.
4. **Annonces** : lis le calcul, ouvre la fiche et décide. Marque-la Vu, Ignoré ou Acheté.

Modifier un profil ou recalculer n'envoie jamais d'alerte.

### Commandes

```
.venv/bin/python -m bot.radar lancer                                  # page et envoi des alertes, sans le bot
.venv/bin/python -m bot.radar importer annonces exemples/annonces.csv # --historique : sans aucune alerte
.venv/bin/python -m bot.radar importer comparables exemples/ventes.csv
.venv/bin/python -m bot.radar importer taux mes-taux.csv              # colonnes : de, vers, taux, date, source
.venv/bin/python -m bot.radar ajouter '{"url": "https://www.vinted.fr/items/1", "titre": "Veste", "categorie": "Vestes", "devise": "EUR", "prix": "50"}'
.venv/bin/python -m bot.radar rejouer                                 # recalcule tout, sans aucune alerte
.venv/bin/python -m bot.radar exporter decisions.csv                  # --tout : aussi les anciennes décisions
.venv/bin/python -m bot.radar mesures
.venv/bin/python -m pytest -q
.venv/bin/python outils/benchmark_radar.py
```

Pour agir sur la base de démo, ajoute `--base radar-demo.db` juste après `bot.radar`.

### Fichiers à importer

CSV (séparé par `;`, `,` ou tabulation) ou JSONL, en UTF-8, 10 Mo et 50 000 lignes au plus. Pars des modèles du dossier `exemples`. Pour de vraies données, **retire la colonne `type`** : `synthetique` désigne une donnée fictive, jamais mélangée aux vraies. N'importe que des données que tu as le droit d'utiliser. Une ligne invalide est signalée avec son numéro et la raison, les autres passent. Une colonne inconnue, comme le nom du vendeur, est ignorée et n'est pas conservée.

- **Annonces**, obligatoires : `titre`, `categorie`, `devise`, et `url` ou `id_source`. Facultatives : `source`, `marque` (ou artiste), `modele` (ou atelier), `variante`, `taille`, `dimensions`, `etat`, `preuve_attribution`, `pays`, `prix`, `port_entrant`, `protection`, `taxes_douane`, `remise_en_etat`, `autres_achat`, `date_publication`, `date_publication_fiable`.
- **Frais** : un nombre est connu, `0` veut dire gratuit et confirmé, vide veut dire inconnu, `non applicable` et `inclus` comptent zéro. Pour une estimation : `port_entrant_statut` = `estime`, `port_entrant_nature` = `hypothese` ou `bareme`, `port_entrant_origine`, et `port_entrant_date_bareme` pour un barème.
- **Ventes** : `id`, `reference` ou `url`, `date`, `statut` (VENDU, AFFICHE, INVENDU), `marche`, `devise`, `prix`, `base` (convenu, marteau, frais_inclus), `provenance`, et les mêmes champs d'article. Pour convertir un prix au marteau : `frais_acheteur_pct` ou `frais_acheteur_montant`, avec `methode_frais`.

### Comment il décide

1. **Verrous.** Mauvais modèle, variante, taille, état ou pays, lot, réplique, article pour pièces, mot exclu ou budget dépassé : Rejet, sans calculer de cote.
2. **Inconnues.** Taille, état, attribution, frais, date exigée ou taux de change manquants : À vérifier, jamais Alerte.
3. **Cote.** Seulement des articles VENDUS, distincts, de même modèle, variante, état, taille, attribution, pays et base de prix, sur 180 jours. La revente prudente est le P25, le prix que trois ventes sur quatre ont atteint ou dépassé. Les ventes écartées sont listées avec la raison.
4. **Coût complet** = prix + port + protection + taxes et douane + remise en état + autres frais. **Marge prudente** = P25 - frais de revente - coût complet.
5. **Confiance.** Haute : 8 ventes et un écart (P75 - P25) d'au plus 35 % de la médiane. Moyenne : 4 ventes et 60 %. Un frais estimé la baisse d'un niveau. Ce n'est pas une probabilité.
6. **Alerte** si la confiance est au moins moyenne, avec 25 € et 25 % de marge au minimum (réglables). En dessous : Rejet.

Le radar ne certifie jamais l'authenticité. Une annonce donne une seule alerte, même si plusieurs profils la veulent, si tu l'importes deux fois ou si l'ordinateur redémarre. Une seconde alerte, une seule, est possible si une baisse de prix la rend de nouveau intéressante.

Deux choix à connaître : un frais d'achat saisi dans un **profil** compte comme une estimation, puisqu'il ne vient pas de l'annonce. Et une annonce renvoyée sans aucun changement n'est pas recalculée ; pour cela, touche « Recalculer ».

### Recevoir ses alertes sur Telegram

Par défaut, elles restent dans le simulateur (page « Envois »). Pour les recevoir dans ta conversation avec le bot, mets `RADAR_TELEGRAM=oui` dans `.env`, puis relance le bot. Les anciennes alertes ne partent pas. Un envoi raté est réessayé 5 fois, de plus en plus lentement. Si le bot ne sait pas si un message est arrivé, il le signale dans « Envois » et ne le renvoie pas tout seul.

### Vitesse mesurée

`python outils/benchmark_radar.py` : 10 000 annonces fictives distinctes, 20 profils qui se recouvrent, 5 400 comparables, 50 entrées par seconde pendant 222 secondes après 500 entrées d'échauffement. S'y ajoutent 800 doublons, 200 baisses de prix et 100 lignes invalides. Débit réel : 50,0 par seconde, aucune panne, aucune alerte en double.

| De la réception à l'enregistrement définitif | Nombre | p50 | p95 | p99 |
|---|---|---|---|---|
| **Alertes** (objectif : p95 de 200 ms) | 3 518 | 7,2 ms | **10,7 ms** | 16,0 ms |
| Alertes sans nouvel envoi | 76 | 7,2 ms | 11,0 ms | 15,8 ms |
| À vérifier | 3 127 | 6,9 ms | 9,8 ms | 15,3 ms |
| Rejets | 3 479 | 5,2 ms | 8,6 ms | 13,4 ms |
| Doublons | 800 | 1,7 ms | 2,5 ms | 8,4 ms |
| Lignes invalides | 100 | 0,7 ms | 0,8 ms | 0,9 ms |

De la mise en file à la remise au simulateur : p50 250 ms, p95 485 ms, p99 495 ms (3 518 envois), car la file est relue toutes les demi-secondes.

Machine : serveur Linux, 4 cœurs Intel Xeon à 2,1 GHz, Python 3.12.3, SQLite 3.45.1 sur disque, WAL et `synchronous=FULL`. Le détail est dans `outils/benchmark_resultat.json`. Ce n'est pas une mesure sur ton Mac : relance la commande pour l'obtenir (5 minutes). Rien n'est mesuré entre la publication d'une annonce et son arrivée dans le radar.

### Où en est le radar

- **Fait** : saisie, imports CSV et JSONL, profils et règles versionnés, cote, décision expliquée, doublons, alerte unique et réarmement, file d'envoi, simulateur, Telegram en option, page locale, export, mesures, démo, exemple céramique FR/CH.
- **Testé** : calculs et bornes exactes, verrous, inconnues, confiance, change, doublons, deux programmes en même temps, reprise après arrêt, pannes du canal, export, démo sans réseau. Les tests n'appellent ni Vinted ni Telegram.
- **Reste à faire** : essai sur un vrai Mac, premier envoi réel sur Telegram, tes vrais frais et tes vraies ventes. Aucun flux d'annonces en temps réel n'est branché : il faudrait d'abord une autorisation écrite et des limites documentées.

### Parler au bot sur Telegram

Tout se fait avec les boutons du menu, en bas de l'écran : nouvelle recherche, mes recherches, mes favoris, vérifier maintenant, pause, aide. « Aide » donne aussi accès au radar et à la lecture de Vinted.

Tout ce qui suit demande que la lecture de Vinted soit active.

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

- au moins 8 annonces semblables (5 pour un modèle précis), et pas plus de 2 par vendeur ;
- un article porté n'est jamais comparé à du neuf, ni une taille adulte à une taille enfant ;
- les prix aberrants (3 fois au-dessus ou au-dessous du prix médian) sont retirés ;
- si les prix restent trop éloignés les uns des autres, il n'y a pas de prix habituel.

Sans prix habituel, pas d'alerte. Ces annonces restent visibles avec « Voir les autres annonces ».

Le type de vêtement est reconnu même avec une faute ou au pluriel. Si tu en donnes plusieurs (`t-shirt cardigan Universal Works`), le bot cherche l'un **ou** l'autre.

### Anti-arnaques

Activé par défaut, réglable avec « Anti-arnaques ». Chaque indice vaut des points ; à partir de 3, l'annonce est écartée, en dessous elle est montrée avec un avertissement.

| Points | Indice |
|---|---|
| 3 | contact ou paiement hors de Vinted (téléphone, e-mail, WhatsApp, PayPal, virement…) |
| 3 | contrefaçon annoncée |
| 3 | moins de 3 étoiles, avec au moins 3 avis |
| 2 | de 3 à 4 étoiles, avec au moins 3 avis |
| 2 | aucun avis |
| 2 | photos d'illustration, du site ou générées, quand l'annonce le dit |
| 2 | même article en ligne au moins 3 fois, chez un vendeur de moins de 5 avis |
| 1 | une seule photo |
| 1 | description de moins de 15 lettres |
| 1 | remise en main propre uniquement |

Un prix bas n'est jamais un indice. Les trois derniers indices ne comptent plus dès qu'un vendeur a 5 avis. « Pas de paiement hors Vinted » ne compte évidemment pas. Le bot n'utilise pas d'IA et ne reconnaît pas une photo générée que l'annonce ne signale pas.

## Réglages

Ouvre `config.yaml` avec le Bloc-notes pour ajouter des marques, changer des tailles ou les seuils. 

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
| `bot/serveur.py` | version toujours allumée, lance aussi le radar |
| `bot/radar/modeles.py`, `texte.py` | ce qu'est une annonce, une vente ou un profil valide ; normalisation |
| `bot/radar/regles.py`, `cote.py` | filtres, coûts, cote, confiance et décision, sans base ni réseau |
| `bot/radar/pipeline.py` | chemin unique d'une annonce, jusqu'à l'enregistrement de la décision et de l'alerte |
| `bot/radar/stockage.py`, `migrations/` | base `radar.db`, séparée de `vinted.db` |
| `bot/radar/notification.py` | file d'envoi, simulateur, Telegram |
| `bot/radar/importation.py`, `export.py` | fichiers CSV et JSONL |
| `bot/radar/web.py`, `gabarits/` | page locale |
| `deploy/lancer-mac.sh` | lancement et mise à jour sur Mac |
| `deploy/installer.sh` | installation et mise à jour du serveur en une ligne |
