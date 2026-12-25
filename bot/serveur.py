"""Version toujours allumée, pour un serveur en ligne.

- Répond tout de suite sur Telegram (/cherche, /liste, /stop, /pause…).
- Vérifie Vinted toutes les N minutes (config.yaml : intervalle_minutes).

Lancement : python -m bot.serveur
"""
import logging
import queue
import subprocess
import threading
import time

from . import config as cfg
from .bilan import bilan_general, premier_bilan
from .collecte import ClientVinted
from .conversation import Conversation
from .db import Base
from .main import passe, traiter
from .telegram import appeler

log = logging.getLogger("bot.serveur")

COMMANDES = [
    {"command": "cherche", "description": "Nouvelle recherche précise"},
    {"command": "liste", "description": "Mes recherches"},
    {"command": "stop", "description": "Supprimer une recherche (ex. /stop 3)"},
    {"command": "pause", "description": "Couper les alertes"},
    {"command": "reprise", "description": "Relancer les alertes"},
    {"command": "maintenant", "description": "Vérifier Vinted tout de suite"},
    {"command": "aide", "description": "Aide"},
]


PAGES_PREMIERE_FOIS = 3  # une nouvelle recherche remonte plus loin que les nouveautés
MAINTENANT = "maintenant"


def version() -> str:
    """Identifiant court du code installé, pour vérifier qu'une mise à jour est passée."""
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cfg.RACINE,
                              capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def dire(c, texte: str):
    appeler(c.telegram_token, "sendMessage", chat_id=c.telegram_chat_id, text=texte,
            parse_mode="HTML", disable_web_page_preview=True)


def passe_complete(c, base: Base, client: ClientVinted, demandee: bool = False):
    """Vérifie toutes les recherches. Demandée par /maintenant, elle répond toujours."""
    if base.lire("pause") == "1" and not demandee:
        return
    try:
        bilans = passe(c, base, client, c.recherches + base.recherches())
        if demandee:
            dire(c, bilan_general(bilans))
    except Exception:
        log.exception("Erreur pendant la passe Vinted")
        if demandee:
            dire(c, "Oups, la vérification a échoué de mon côté. Je réessaie bientôt.")


def premiere_fois(c, base: Base, client: ClientVinted, recherche):
    """Lance une recherche tout juste créée et raconte le résultat."""
    try:
        dire(c, premier_bilan(traiter(c, base, client, recherche, pages=PAGES_PREMIERE_FOIS)))
    except Exception:
        log.exception("Erreur pendant la première recherche")
        dire(c, f"Oups, je n'ai pas pu vérifier la recherche n° {recherche.id}. "
                "Elle est enregistrée, je réessaie bientôt.")


def boucle_vinted(c, demandes: queue.Queue):
    """Fil de fond, seul à parler à Vinted : une passe toutes les N minutes et, entre
    deux, les demandes venues de Telegram (nouvelle recherche ou /maintenant)."""
    base = Base(c.db_path)  # connexion propre à ce fil
    client = ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6))
    intervalle = c.reglages.get("intervalle_minutes", 5) * 60
    prochaine = time.monotonic()
    while True:
        try:
            demande = demandes.get(timeout=max(0, prochaine - time.monotonic()))
        except queue.Empty:
            demande = None
        if demande is None or demande == MAINTENANT:
            passe_complete(c, base, client, demandee=demande == MAINTENANT)
            prochaine = time.monotonic() + intervalle
        else:
            premiere_fois(c, base, client, demande)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    c = cfg.charger()
    if not c.telegram_token or not c.telegram_chat_id:
        raise SystemExit("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant dans .env")

    base = Base(c.db_path)
    conv = Conversation(base)
    demandes: queue.Queue = queue.Queue()
    threading.Thread(target=boucle_vinted, args=(c, demandes), daemon=True).start()

    appeler(c.telegram_token, "setMyCommands", commands=COMMANDES)
    dire(c, f"🟢 Bot Vinted démarré (version {version() or 'inconnue'}). "
            "Envoie /aide pour voir ce que je sais faire.")
    log.info("Bot démarré, en attente des messages Telegram")

    decalage = None
    while True:
        maj = appeler(c.telegram_token, "getUpdates", delai=30, timeout=30,
                      offset=decalage, allowed_updates=["message"])
        if maj is None:
            time.sleep(5)  # réseau ou Telegram indisponible : on réessaie calmement
            continue
        for u in maj:
            decalage = u["update_id"] + 1
            msg = u.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            texte = msg.get("text") or ""
            # Sécurité : le bot n'obéit qu'à ta conversation.
            if chat != str(c.telegram_chat_id) or not texte:
                continue
            demande = None
            if texte.lower().startswith("/maintenant"):
                demande = MAINTENANT
                reponse = "🔎 Je vérifie Vinted maintenant, je te dis ce que ça donne."
            else:
                try:
                    reponse = conv.repondre(texte)
                    demande = conv.nouvelle
                except Exception:
                    log.exception("Erreur en traitant un message")
                    reponse = "Oups, une erreur de mon côté. Réessaie ou envoie /aide."
            dire(c, reponse)
            if demande:  # après la confirmation, pour garder les messages dans l'ordre
                demandes.put(demande)


if __name__ == "__main__":
    main()
