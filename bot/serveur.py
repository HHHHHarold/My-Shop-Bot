"""Version toujours allumée, pour un serveur en ligne.

- Répond tout de suite sur Telegram, aux messages comme aux boutons.
- Vérifie Vinted toutes les N minutes (config.yaml : intervalle_minutes).

Lancement : python -m bot.serveur
"""
import html
import logging
import os
import queue
import re
import subprocess
import threading
import time

from . import claviers
from . import config as cfg
from .bilan import (affaires, alerte_panne, autre_taille, autres, bilan_general, premier_bilan,
                    suite, toutes)
from .claviers import Reponse
from .collecte import ClientVinted, VintedBloque, VintedInjoignable
from .confiance import Confiance
from .conversation import (MAINTENANT, MISE_A_JOUR, AutreTaille, Conversation, VoirAnnonces,
                           resume)
from .db import Base
from .main import envoyer_alerte, passe, traiter
from .scoring import a_signaler, sans_marche
from .site import SONDAGE_S, ClientSite, Site
from .telegram import appeler

log = logging.getLogger("bot.serveur")

COMMANDES = [
    {"command": "cherche", "description": "Nouvelle recherche"},
    {"command": "liste", "description": "Mes recherches"},
    {"command": "favoris", "description": "Mes favoris"},
    {"command": "maintenant", "description": "Vérifier Vinted tout de suite"},
    {"command": "aide", "description": "Aide et boutons"},
]
BOUTON_INCONNU = "Ce bouton ne marche plus. Sers-toi du menu en bas."

ANNONCES_MONTREES = 3  # après « Vérifier maintenant » ou « Autre taille »
ANNONCES_PAR_LOT = 5   # après « Voir les annonces »
PAGES_PREMIERE_FOIS = 3  # une nouvelle recherche remonte plus loin que les nouveautés
ATTENTE_RESEAU = 60  # une coupure de réseau (Mac qui se réveille) passe vite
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


def dire(c, texte: str, clavier: dict | None = None, repond_a: int | None = None,
         muet: bool = False):
    envoi = {"chat_id": c.telegram_chat_id, "disable_web_page_preview": True,
             "reply_markup": clavier}
    if muet:  # le message arrive sans sonner
        envoi["disable_notification"] = True
    if repond_a:
        envoi["reply_parameters"] = {"message_id": repond_a, "allow_sending_without_reply": True}
    if appeler(c.telegram_token, "sendMessage", text=texte, parse_mode="HTML", **envoi) is None:
        # Mise en forme refusée ou réseau instable : second essai en texte simple.
        brut = html.unescape(re.sub(r"<[^>]+>", "", texte))
        appeler(c.telegram_token, "sendMessage", text=brut, **envoi)


def remplacer(c, message: dict, texte: str, clavier: dict | None) -> bool:
    """Modifie un message déjà envoyé ; sous une photo, le texte est une légende."""
    envoi = {"chat_id": c.telegram_chat_id, "message_id": message["message_id"],
             "parse_mode": "HTML", "reply_markup": clavier}
    if message.get("photo"):
        return appeler(c.telegram_token, "editMessageCaption", caption=texte, **envoi) is not None
    return appeler(c.telegram_token, "editMessageText", text=texte,
                   disable_web_page_preview=True, **envoi) is not None


class Veilleur:
    """Seul à parler à Vinted. Quand Vinted refuse, il espace ses essais au lieu d'insister."""

    def __init__(self, c, base: Base, client: ClientVinted):
        self.c, self.base, self.client = c, base, client
        self.intervalle = c.reglages.get("intervalle_minutes", 5) * 60
        self.attente = self.intervalle

    def pour(self, base, client) -> "Veilleur":
        """Le même veilleur, avec la base d'un utilisateur du site."""
        return Veilleur(self.c, base, client)

    def _noter(self, erreur, deja_dit: bool):
        """Prévient une seule fois quand Vinted ne répond plus, et une fois quand ça revient."""
        en_panne = self.base.lire("panne_vinted") == "1"
        deja_dit = deja_dit or self.base.lire("pause") == "1"
        if isinstance(erreur, VintedInjoignable):
            if isinstance(erreur, VintedBloque):  # insister prolongerait le refus
                self.attente = min(max(self.attente * 2, ATTENTE_PANNE_MIN), ATTENTE_PANNE_MAX)
            else:
                self.attente = min(self.intervalle, ATTENTE_RESEAU)
            log.warning("Vinted injoignable, prochain essai dans %d min", self.attente // 60)
            if not en_panne:
                self.base.ecrire("panne_vinted", "1")
                if not deja_dit:
                    dire(self.c, alerte_panne(erreur))
        else:
            self.attente = self.intervalle
            if en_panne:
                self.base.ecrire("panne_vinted", "0")
                if self.base.lire("pause") != "1":
                    dire(self.c, "Vinted répond à nouveau, je reprends la surveillance.")

    def fiables(self, b, liste, nombre: int, depart: int = 0,
                confiance: Confiance | None = None, sauf=frozenset()) -> list:
        """Les premières annonces de liste(b), vendeur vérifié ; retire du bilan les suspectes."""
        confiance = confiance or Confiance(self.base, self.client)
        confiance.observer(b.correspondent)
        choix, suspectes = [], set()
        for a, ev in liste(b)[depart:]:
            if len(choix) == nombre:
                break
            if a.id in sauf:
                continue
            ev = ev or sans_marche(a, self.c.reglages)
            verdict = confiance.verifier(a, ev)
            if verdict.reporte:
                break
            if verdict.suspecte:
                suspectes.add(a.id)
            else:
                choix.append((a, ev))
        b.retirer(suspectes)
        return choix

    def montrer(self, recherche, choix: list) -> int:
        """Envoie ces annonces avec leurs boutons, même déjà envoyées. Renvoie leur nombre."""
        montrees = 0
        for a, ev in choix:
            # Trop ordinaire pour une alerte : si son prix baisse, on préviendra.
            envoyee = self.base.deja_envoyee(a.id) or a_signaler(ev, recherche.prix_max)
            montrees += envoyer_alerte(self.c, self.base, self.client, ev, recherche, envoyee)
        return montrees

    def montrer_meilleures(self, bilans: list) -> int:
        """Les meilleures affaires, en alternant les recherches, sans répéter
        celles que la vérification vient d'envoyer."""
        vues = set().union(*(b.ids_envoyes for b in bilans))
        confiance, montrees, files = Confiance(self.base, self.client), 0, list(bilans)
        while files and montrees < ANNONCES_MONTREES:
            b = files.pop(0)
            choix = self.fiables(b, affaires, 1, confiance=confiance, sauf=vues)
            if choix:
                vues.add(choix[0][0].id)
                montrees += self.montrer(b.recherche, choix)
                files.append(b)
        return montrees

    def voir_annonces(self, demande: VoirAnnonces):
        try:
            r, debut = demande.recherche, demande.depart
            bilan = traiter(self.c, self.base, self.client, r, pages=PAGES_PREMIERE_FOIS,
                            alerter=False)
            liste = autres if demande.autres else affaires
            choix = self.fiables(bilan, liste, ANNONCES_PAR_LOT, debut)
            fin = debut + len(choix)
            montrees = self.montrer(r, choix)
            reste = choix and len(liste(bilan)) > fin
            action = "autres" if demande.autres else "annonces"
            dire(self.c, suite(bilan, liste(bilan), debut, montrees, demande.autres),
                 claviers.lignes(
                [claviers.bouton("Voir les suivantes", f"r:{action}:{r.id}:{fin}")]
                if reste else [],
                [claviers.bouton("Voir les autres annonces", f"r:autres:{r.id}")]
                if not demande.autres and not reste and autres(bilan) else [],
                [claviers.bouton("Régler cette recherche", f"r:voir:{r.id}")]))
            self._noter(bilan.erreur, deja_dit=True)
        except Exception:
            log.exception("Erreur en montrant les annonces")
            dire(self.c, "Oups, je n'ai pas pu lire les annonces. Réessaie dans un moment.")

    def passe_complete(self, demandee: bool = False):
        """Vérifie toutes les recherches. Demandée par /maintenant, elle répond toujours."""
        if self.base.lire("pause") == "1" and not demandee:
            return
        try:
            bilans = passe(self.c, self.base, self.client,
                           self.c.recherches + self.base.recherches())
            if demandee:
                montrees = self.montrer_meilleures(bilans)
                boutons = [[claviers.bouton(f"Voir : {resume(b.recherche)}",
                                            f"r:{'annonces' if affaires(b) else 'autres'}:"
                                            f"{b.recherche.id}")]
                           for b in bilans if b.recherche.id and b.candidates]
                dire(self.c, bilan_general(bilans, montrees), claviers.lignes(*boutons[:20]))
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
            dire(self.c, premier_bilan(bilan), claviers.regler(
                recherche.id, len(affaires(bilan)), len(autres(bilan))))
            self._noter(bilan.erreur, deja_dit=True)
        except Exception:
            log.exception("Erreur pendant la première recherche")
            dire(self.c, f"Oups, je n'ai pas pu vérifier la recherche n° {recherche.id}. "
                         "Elle est enregistrée, je réessaie bientôt.")

    def autre_taille(self, demande: AutreTaille):
        """Montre les meilleures annonces dans la taille demandée, puis propose de surveiller."""
        try:
            r = demande.recherche
            bilan = traiter(self.c, self.base, self.client, r, pages=PAGES_PREMIERE_FOIS,
                            alerter=False)
            montrees = self.montrer(r, self.fiables(bilan, toutes, ANNONCES_MONTREES))
            dire(self.c, autre_taille(bilan, montrees), claviers.lignes([claviers.bouton(
                "Surveiller aussi cette taille",
                f"a:suivre:{demande.annonce_id}:{r.tailles[0]}")]))
            self._noter(bilan.erreur, deja_dit=True)
        except Exception:
            log.exception("Erreur pendant la recherche d'une autre taille")
            dire(self.c, "Oups, la recherche a échoué de mon côté. Réessaie dans un moment.")


def relier_site(c, veilleur: Veilleur) -> Site | None:
    url, cle = getattr(c, "site_url", ""), getattr(c, "cle_bot", "")
    if not url or not cle:
        return None
    try:
        return Site(veilleur, ClientSite(url, cle))
    except ValueError as e:
        log.error("Site non relié : %s", e)
        return None


def annoncer_site(c, site: Site):
    """Au démarrage, dit sur Telegram si le site est bien relié, et sinon pourquoi."""
    souci = site.tester()
    dire(c, f"Le site n'est pas relié : {souci}" if souci else "Le site Ma Veille est relié.",
         muet=not souci)


def couper_alertes(c, base: Base):
    """Avec le site relié, Telegram se tait. Une seule fois : ensuite, le bouton
    « Relancer les alertes » garde le dernier mot."""
    if getattr(c, "site_url", "") and getattr(c, "cle_bot", "") and not base.lire("alertes_coupees"):
        base.ecrire("pause", "1")
        base.ecrire("alertes_coupees", "1")


def sans_casse(travail):
    """Un souci avec le site ne doit jamais arrêter la surveillance pour Telegram."""
    try:
        travail()
    except Exception:
        log.exception("Erreur dans l'échange avec le site")


def boucle_vinted(c, demandes: queue.Queue):
    """Fil de fond : une passe toutes les N minutes et, entre deux, les demandes venues
    de Telegram (nouvelle recherche ou /maintenant) ou du site."""
    veilleur = Veilleur(c, Base(c.db_path),  # connexion propre à ce fil
                        ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6)))
    site = relier_site(c, veilleur)
    if site:
        sans_casse(lambda: annoncer_site(c, site))
    derniere = float("-inf")  # heure réelle : time.monotonic s'arrête quand un Mac dort
    while True:
        reste = max(0.0, derniere + veilleur.attente - time.time())
        try:
            demande = demandes.get(timeout=min(reste, SONDAGE_S) if site else reste)
        except queue.Empty:
            demande = None
            if site and reste > SONDAGE_S:  # pas encore l'heure de la passe
                sans_casse(site.repondre)
                continue
        if demande is None or demande == MAINTENANT:
            if site:  # quelqu'un attend peut-être une réponse : il passe avant la surveillance
                sans_casse(site.repondre)
            veilleur.passe_complete(demandee=demande == MAINTENANT)
            if site:
                sans_casse(site.passer)
            derniere = time.time()
        elif isinstance(demande, AutreTaille):
            veilleur.autre_taille(demande)
        elif isinstance(demande, VoirAnnonces):
            veilleur.voir_annonces(demande)
        else:
            veilleur.premiere_fois(demande)


def traiter_message(c, conv: Conversation, message: dict):
    try:
        reponse = conv.repondre(message["text"])
    except Exception:
        log.exception("Erreur en traitant un message")
        conv.demande = None
        reponse = Reponse("Oups, une erreur de mon côté. Réessaie dans un moment.")
    dire(c, reponse.texte, reponse.clavier)


def traiter_bouton(c, conv: Conversation, appui: dict):
    message = appui["message"]
    try:
        reponse = conv.appuyer(appui.get("data") or "")
    except Exception:
        log.exception("Erreur en traitant un bouton")
        conv.demande = None
        reponse = Reponse(bulle=BOUTON_INCONNU)
    # Sans cette réponse, Telegram laisse le bouton « en chargement ».
    appeler(c.telegram_token, "answerCallbackQuery", callback_query_id=appui["id"],
            text=reponse.bulle or None)
    if appui.get("data", "").startswith("a:oui:") and reponse.texte:
        appeler(c.telegram_token, "editMessageReplyMarkup", chat_id=c.telegram_chat_id,
                message_id=message["message_id"],
                reply_markup=claviers.alerte(int(appui["data"].split(":")[2]), favori=True))
    if not reponse.texte:
        return
    if reponse.remplace and remplacer(c, message, reponse.texte, reponse.clavier):
        return
    dire(c, reponse.texte, reponse.clavier,
         None if reponse.remplace else message["message_id"])


def recevoir(c, conv: Conversation, maj: dict):
    """Traite une nouveauté Telegram et renvoie l'éventuel travail à faire ensuite."""
    appui = maj.get("callback_query")
    message = (appui or maj).get("message") or {}
    # Sécurité : le bot n'obéit qu'à ta conversation.
    if str((message.get("chat") or {}).get("id", "")) != str(c.telegram_chat_id):
        return None
    if appui:
        traiter_bouton(c, conv, appui)
    elif message.get("text"):
        traiter_message(c, conv, message)
    else:
        return None
    return conv.demande


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    c = cfg.charger()
    if not c.telegram_token or not c.telegram_chat_id:
        raise SystemExit("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant dans .env")

    base = Base(c.db_path)
    couper_alertes(c, base)
    # lancer.command fournit ce chemin : y créer un fichier demande une mise à jour.
    relance = os.getenv("BOT_FICHIER_RELANCE", "")
    conv = Conversation(base, mise_a_jour=bool(relance))
    demandes: queue.Queue = queue.Queue()
    threading.Thread(target=boucle_vinted, args=(c, demandes), daemon=True).start()

    appeler(c.telegram_token, "setMyCommands", commands=COMMANDES)
    dire(c, f"Je suis en route (version {version() or 'inconnue'}). "
            "Tout se passe avec les boutons en bas de l'écran.",
         claviers.menu(base.lire("pause") == "1"), muet=base.lire("pause") == "1")
    log.info("Bot démarré, en attente des messages Telegram")

    decalage = None
    while True:
        maj = appeler(c.telegram_token, "getUpdates", delai=30, timeout=30, offset=decalage,
                      allowed_updates=["message", "callback_query"])
        if maj is None:
            time.sleep(5)  # réseau ou Telegram indisponible : on réessaie calmement
            continue
        for u in maj:
            decalage = u["update_id"] + 1
            demande = recevoir(c, conv, u)
            if demande == MISE_A_JOUR:
                # On accuse réception de l'appui, sinon il serait relu à chaque démarrage.
                if appeler(c.telegram_token, "getUpdates", timeout=0, offset=decalage) is None:
                    dire(c, "Oups, Telegram ne répond pas bien. Réessaie dans un moment.")
                    continue
                with open(relance, "w"):
                    pass
                log.info("Mise à jour demandée, arrêt")
                return
            if demande:  # après la réponse, pour garder les messages dans l'ordre
                demandes.put(demande)


if __name__ == "__main__":
    main()
