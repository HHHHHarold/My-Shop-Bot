"""Version toujours allumée, pour un serveur en ligne.

- Répond tout de suite sur Telegram (/cherche, /liste, /stop, /pause…).
- Vérifie Vinted toutes les N minutes (config.yaml : intervalle_minutes).

Lancement : python -m bot.serveur
"""
import logging
import threading
import time

from . import config as cfg
from .collecte import ClientVinted
from .conversation import Conversation
from .db import Base
from .main import passe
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


def boucle_vinted(c, reveil: threading.Event, arret: threading.Event):
    """Fil de fond : une passe Vinted, puis attente (ou réveil par /maintenant)."""
    base = Base(c.db_path)  # connexion propre à ce fil
    client = ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6))
    intervalle = c.reglages.get("intervalle_minutes", 5) * 60
    while not arret.is_set():
        if base.lire("pause") != "1":
            recherches = c.recherches + base.recherches()
            if recherches:
                try:
                    passe(c, base, client, recherches)
                except Exception:
                    log.exception("Erreur pendant la passe Vinted")
        reveil.wait(intervalle)
        reveil.clear()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    c = cfg.charger()
    if not c.telegram_token or not c.telegram_chat_id:
        raise SystemExit("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant dans .env")

    base = Base(c.db_path)
    conv = Conversation(base)
    reveil, arret = threading.Event(), threading.Event()
    threading.Thread(target=boucle_vinted, args=(c, reveil, arret), daemon=True).start()

    appeler(c.telegram_token, "setMyCommands", commands=COMMANDES)
    appeler(c.telegram_token, "sendMessage", chat_id=c.telegram_chat_id,
            text="🟢 Bot Vinted démarré. Envoie /aide pour voir ce que je sais faire.")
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
            if texte.lower().startswith("/maintenant"):
                reveil.set()
                reponse = "🔎 Je vérifie Vinted maintenant, les alertes arrivent dans un instant."
            else:
                try:
                    reponse = conv.repondre(texte)
                except Exception:
                    log.exception("Erreur en traitant un message")
                    reponse = "Oups, une erreur de mon côté. Réessaie ou envoie /aide."
            appeler(c.telegram_token, "sendMessage", chat_id=chat, text=reponse,
                    parse_mode="HTML", disable_web_page_preview=True)


if __name__ == "__main__":
    main()
