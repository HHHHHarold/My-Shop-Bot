"""File d'envoi : un programme séparé lit les alertes enregistrées et les remet à ton canal.

États : pending (à envoyer), retry (nouvel essai prévu), sent (remis), failed (abandonné).
« ambigu » signale un envoi dont on ne sait pas s'il est arrivé : il n'est jamais rejoué seul.
"""
import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from .config import ConfigRadar
from .stockage import BaseRadar, iso, maintenant

log = logging.getLogger("bot.radar")

BAIL = timedelta(seconds=120)      # au-delà, un envoi commencé est considéré comme interrompu
ATTENTE_BASE_S, ATTENTE_MAX_S = 5, 900


@dataclass
class Envoi:
    """Réponse d'un canal. etat : « ok », « reessayer », « refus » ou « ambigu »."""
    etat: str
    detail: str = ""
    attendre_s: int = 0


class Simulateur:
    """Boîte de réception locale. La clé unique rend un second essai sans effet."""
    nom, rejouable, par_minute = "simulateur", True, None

    def __init__(self, base: BaseRadar):
        self.base = base

    def envoyer(self, cle: str, texte: str, lien: str) -> Envoi:
        with self.base.transaction() as cx:
            cx.execute("INSERT OR IGNORE INTO messages_simules VALUES (?, ?, ?, ?)",
                       (cle, texte, lien, iso(maintenant())))
        return Envoi("ok")


class CanalTelegram:
    """Ta conversation Telegram, avec le jeton et le destinataire du .env."""
    nom, rejouable = "telegram", False

    def __init__(self, config: ConfigRadar):
        self.config, self.par_minute = config, config.messages_par_minute

    def envoyer(self, cle: str, texte: str, lien: str) -> Envoi:
        from ..claviers import lien as bouton_lien
        from ..claviers import lignes
        from ..telegram import envoyer_suivi
        clavier = lignes([bouton_lien("Ouvrir la fiche", lien)]) if lien else None
        return Envoi(*envoyer_suivi(self.config.telegram_jeton, self.config.telegram_destinataire,
                                    texte, clavier))


def canaux(base: BaseRadar, config: ConfigRadar) -> dict:
    actifs = [Simulateur(base)] + ([CanalTelegram(config)] if config.telegram_actif else [])
    return {c.nom: c for c in actifs}


class Facteur:
    def __init__(self, base: BaseRadar, config: ConfigRadar, canaux_actifs: dict | None = None,
                 horloge=maintenant):
        self.base, self.config, self.horloge = base, config, horloge
        self.canaux = canaux(base, config) if canaux_actifs is None else canaux_actifs

    def _reprendre(self, cx, quand):
        """Un envoi coupé en plein vol a pu arriver : on ne le rejoue que si c'est sans risque."""
        for x in cx.execute("SELECT id, canal FROM envois WHERE en_cours_utc < ?",
                            (iso(quand - BAIL),)).fetchall():
            canal = self.canaux.get(x["canal"])
            if canal and canal.rejouable:
                cx.execute("UPDATE envois SET en_cours_utc = NULL, etat = 'retry' WHERE id = ?", (x["id"],))
            else:
                cx.execute("UPDATE envois SET en_cours_utc = NULL, etat = 'failed', ambigu = 1, erreur = ?"
                           " WHERE id = ?", ("Envoi interrompu : regarde si le message est arrivé.", x["id"]))

    def _prendre(self):
        """Réserve le prochain envoi, dans le respect du débit de son canal."""
        quand = self.horloge()
        with self.base.transaction() as cx:
            self._reprendre(cx, quand)
            for nom, canal in self.canaux.items():
                if canal.par_minute:
                    depuis = cx.execute("SELECT MAX(derniere_tentative_utc) FROM envois WHERE canal = ?",
                                        (nom,)).fetchone()[0]
                    if depuis and depuis > iso(quand - timedelta(seconds=60 / canal.par_minute)):
                        continue
                x = cx.execute(
                    "SELECT e.*, a.cle, a.contenu, n.verdict FROM envois e JOIN alertes a ON a.id = e.alerte_id"
                    " JOIN annonces n ON n.id = a.annonce_id WHERE e.etat IN ('pending', 'retry')"
                    " AND e.en_cours_utc IS NULL AND e.canal = ? AND e.prochain_essai_utc <= ?"
                    " ORDER BY e.prochain_essai_utc, e.id LIMIT 1", (nom, iso(quand))).fetchone()
                if x is None:
                    continue
                if x["verdict"] != "ALERTE":
                    cx.execute("UPDATE envois SET etat = 'failed', erreur = ? WHERE id = ?",
                               ("Périmée : l'annonce n'est plus en alerte.", x["id"]))
                    return False
                cx.execute("UPDATE envois SET en_cours_utc = ?, derniere_tentative_utc = ?,"
                           " tentatives = tentatives + 1 WHERE id = ?", (iso(quand), iso(quand), x["id"]))
                return {**dict(x), "tentatives": x["tentatives"] + 1}
        return None

    def traiter_un(self) -> bool:
        """Envoie une alerte. Renvoie False s'il n'y a rien à faire pour l'instant."""
        x = self._prendre()
        if x is None:
            return False
        if x is False:
            return True
        contenu = json.loads(x["contenu"])
        canal = self.canaux[x["canal"]]
        try:
            r = canal.envoyer(x["cle"], contenu["texte"], contenu["lien"])
        except Exception as e:  # un canal en panne ne doit pas arrêter les autres envois
            r = Envoi("reessayer" if canal.rejouable else "ambigu", type(e).__name__)
        self._noter(x, r)
        return True

    def _noter(self, x: dict, r: Envoi):
        quand = self.horloge()
        etat, ambigu, prochain, envoye = "failed", 0, x["prochain_essai_utc"], None
        if r.etat == "ok":
            etat, envoye = "sent", iso(quand)
        elif r.etat == "ambigu":
            ambigu = 1
        elif r.etat == "reessayer" and x["tentatives"] < self.config.essais_max:
            attente = max(r.attendre_s, min(ATTENTE_BASE_S * 2 ** (x["tentatives"] - 1), ATTENTE_MAX_S))
            etat, prochain = "retry", iso(quand + timedelta(seconds=attente))
        with self.base.transaction() as cx:
            cx.execute("UPDATE envois SET etat = ?, ambigu = ?, prochain_essai_utc = ?, envoye_utc = ?,"
                       " erreur = ?, en_cours_utc = NULL WHERE id = ?",
                       (etat, ambigu, prochain, envoye, r.detail[:200], x["id"]))
        log.info("Alerte %s : %s (essai %d)", x["cle"], etat, x["tentatives"])

    def vider(self, maximum: int = 100_000) -> int:
        n = 0
        while n < maximum and self.traiter_un():
            n += 1
        return n

    def boucle(self, continuer=lambda: True, pause_s: float = 0.5):
        while continuer():
            try:
                if self.traiter_un():
                    continue
            except Exception:
                log.exception("Erreur dans la file d'envoi")
            time.sleep(pause_s)


def renvoyer(base: BaseRadar, envoi_id: int) -> bool:
    """Nouvel essai demandé à la main, après vérification de ta part."""
    with base.transaction() as cx:
        return cx.execute("UPDATE envois SET etat = 'pending', ambigu = 0, tentatives = 0, erreur = '',"
                          " prochain_essai_utc = ? WHERE id = ? AND etat = 'failed'",
                          (iso(maintenant()), envoi_id)).rowcount > 0
