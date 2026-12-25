"""Version toujours allumée, pour un serveur en ligne.

- Répond tout de suite sur Telegram (/cherche, /liste, /stop, /pause…).
- Vérifie Vinted toutes les N minutes (config.yaml : intervalle_minutes).

Lancement : python -m bot.serveur
"""
import html
import logging
import queue
import re
import subprocess
import threading
import time

from . import config as cfg
from .bilan import alerte_panne, bilan_general, premier_bilan
from .collecte import ClientVinted, VintedInjoignable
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
ATTENTE_PANNE_MIN = 30 * 60
ATTENTE_PANNE_MAX = 4 * 3600


def version() -> str:
    """Identifiant court du code installé, pour vérifier qu'une mise à jour est passée."""
    fichier = cfg.RACINE / "VERSION"  # écrit par l'installateur Mac, qui n'utilise pas git
    if fichier.exists():
        return fichier.read_text().strip()
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cfg.RACINE,
                              capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def dire(c, texte: str):
    envoi = {"chat_id": c.telegram_chat_id, "disable_web_page_preview": True}
    if appeler(c.telegram_token, "sendMessage", text=texte, parse_mode="HTML", **envoi) is None:
        # Mise en forme refusée ou réseau instable : second essai en texte simple.
        brut = html.unescape(re.sub(r"<[^>]+>", "", texte))
        appeler(c.telegram_token, "sendMessage", text=brut, **envoi)


class Veilleur:
    """Seul à parler à Vinted. Quand Vinted refuse, il espace ses essais au lieu d'insister."""

    def __init__(self, c, base: Base, client: ClientVinted):
        self.c, self.base, self.client = c, base, client
        self.intervalle = c.reglages.get("intervalle_minutes", 5) * 60
        self.attente = self.intervalle

    def _noter(self, erreur, deja_dit: bool):
        """Prévient une seule fois quand Vinted ne répond plus, et une fois quand ça revient."""
        en_panne = self.base.lire("panne_vinted") == "1"
        if isinstance(erreur, VintedInjoignable):
            self.attente = min(max(self.attente * 2, ATTENTE_PANNE_MIN), ATTENTE_PANNE_MAX)
            log.warning("Vinted injoignable, prochain essai dans %d min", self.attente // 60)
            if not en_panne:
                self.base.ecrire("panne_vinted", "1")
                if not deja_dit:
                    dire(self.c, alerte_panne(erreur))
        else:
            self.attente = self.intervalle
            if en_panne:
                self.base.ecrire("panne_vinted", "0")
                dire(self.c, "🟢 Vinted répond à nouveau, je reprends la surveillance.")

    def passe_complete(self, demandee: bool = False):
        """Vérifie toutes les recherches. Demandée par /maintenant, elle répond toujours."""
        if self.base.lire("pause") == "1" and not demandee:
            return
        try:
            bilans = passe(self.c, self.base, self.client,
                           self.c.recherches + self.base.recherches())
            if demandee:
                dire(self.c, bilan_general(bilans))
            if bilans:
                self._noter(bilans[-1].erreur, deja_dit=demandee)
        except Exception:
            log.exception("Erreur pendant la passe Vinted")
            if demandee:
                dire(self.c, "Oups, la vérification a échoué de mon côté. Je réessaie bientôt.")

    def premiere_fois(self, recherche):
        """Lance une recherche tout juste créée et raconte le résultat."""
        try:
            bilan = traiter(self.c, self.base, self.client, recherche, pages=PAGES_PREMIERE_FOIS)
            dire(self.c, premier_bilan(bilan))
            self._noter(bilan.erreur, deja_dit=True)
        except Exception:
            log.exception("Erreur pendant la première recherche")
            dire(self.c, f"Oups, je n'ai pas pu vérifier la recherche n° {recherche.id}. "
                         "Elle est enregistrée, je réessaie bientôt.")


def boucle_vinted(c, demandes: queue.Queue):
    """Fil de fond : une passe toutes les N minutes et, entre deux, les demandes venues
    de Telegram (nouvelle recherche ou /maintenant)."""
    veilleur = Veilleur(c, Base(c.db_path),  # connexion propre à ce fil
                        ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6)))
    derniere = float("-inf")
    while True:
        try:
            reste = max(0.0, derniere + veilleur.attente - time.monotonic())
            demande = demandes.get(timeout=reste)
        except queue.Empty:
            demande = None
        if demande is None or demande == MAINTENANT:
            veilleur.passe_complete(demandee=demande == MAINTENANT)
            derniere = time.monotonic()
        else:
            veilleur.premiere_fois(demande)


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
                reponse = "🔎 Je vérifie Vinted maintenant, réponse dans une à deux minutes."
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
