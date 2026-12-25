"""Anti-arnaques : juge une annonce d'après son vendeur et son prix, avec des règles simples.

Les étoiles demandent une requête par vendeur. On ne la fait que pour les annonces sur le
point d'être montrées, et la réponse est gardée quelques jours.
"""
import logging
from dataclasses import dataclass, field

from .collecte import ErreurCollecte
from .scoring import Evaluation

log = logging.getLogger(__name__)

FRAICHEUR_H = 72        # un profil est relu au plus tous les trois jours
NOTE_MIN = 4.0          # étoiles, sur 5
AVIS_PEU_CONNU = 5
AVIS_PRIX_BAS = 10      # en dessous, un prix dérisoire suffit à écarter
PART_DERISOIRE = 0.25   # moins du quart du prix habituel
PART_ETONNANTE = 0.35


@dataclass
class Vendeur:
    avis: int
    note: float | None  # étoiles sur 5, None sans avis


@dataclass
class Verdict:
    suspecte: bool = False
    reporte: bool = False   # trop de vendeurs à lire d'un coup : au prochain passage
    profil: str = ""        # ligne affichée sous l'annonce
    prudence: list[str] = field(default_factory=list)


def lire_profil(donnees: dict) -> Vendeur | None:
    """Traduit la réponse de Vinted ; la note y va de 0 à 1."""
    avis = donnees.get("feedback_count")
    if avis is None:
        detail = [donnees.get(f"{x}_feedback_count") for x in ("positive", "neutral", "negative")]
        if all(x is None for x in detail):
            return None
        avis = sum(x or 0 for x in detail)
    note = donnees.get("feedback_reputation")
    if note is not None:
        note = float(note) * 5 if float(note) <= 1 else float(note)
    return Vendeur(int(avis), note if avis else None)


def juger(vendeur: Vendeur, prix: float, prix_marche: float = 0) -> Verdict:
    part = prix / prix_marche if prix_marche else 1
    if (vendeur.avis == 0 or (vendeur.note is not None and vendeur.note < NOTE_MIN)
            or (part < PART_DERISOIRE and vendeur.avis < AVIS_PRIX_BAS)):
        return Verdict(suspecte=True)
    note = f"⭐ {vendeur.note:.1f} · ".replace(".", ",") if vendeur.note is not None else ""
    v = Verdict(profil=f"{note}{vendeur.avis} avis")
    if vendeur.avis < AVIS_PEU_CONNU:
        v.prudence.append("vendeur encore peu connu")
    if part < PART_ETONNANTE:
        v.prudence.append("prix étonnamment bas, regarde bien les photos")
    return v


class Confiance:
    """Lit et garde les étoiles des vendeurs, dans la limite d'un budget de requêtes."""

    def __init__(self, base, client, budget: int = 10):
        self.base, self.client, self.budget = base, client, budget
        self.active = base.lire("anti_arnaques", "1") == "1"
        self.en_panne = False

    def deja_suspecte(self, annonce, ev: Evaluation | None) -> bool:
        """D'après ce que l'on sait déjà, sans rien demander à Vinted."""
        if not self.active or not annonce.vendeur_id:
            return False
        connu = self.base.vendeur(annonce.vendeur_id, FRAICHEUR_H)
        return connu is not None and juger(Vendeur(*connu), annonce.prix,
                                           ev.prix_marche if ev else 0).suspecte

    def verifier(self, annonce, ev: Evaluation) -> Verdict:
        """Juge l'annonce et note le résultat sur son évaluation."""
        if not self.active:
            return Verdict()
        vendeur = None
        if annonce.vendeur_id:
            connu = self.base.vendeur(annonce.vendeur_id, FRAICHEUR_H)
            if connu is None and not self.en_panne:
                if self.budget <= 0:
                    return Verdict(reporte=True)
                self.budget -= 1
                vendeur = self._demander(annonce.vendeur_id)
            elif connu is not None:
                vendeur = Vendeur(*connu)
        verdict = juger(vendeur, annonce.prix, ev.prix_marche) if vendeur else \
            Verdict(profil="non vérifié", prudence=["je n'ai pas pu lire ses étoiles"])
        ev.vendeur, ev.prudence = verdict.profil, verdict.prudence
        return verdict

    def _demander(self, vendeur_id: int) -> Vendeur | None:
        try:
            vendeur = lire_profil(self.client.vendeur(vendeur_id))
        except ErreurCollecte as e:
            log.warning("Vendeur non vérifié : %s", e)
            self.en_panne = True
            return None
        if vendeur:
            self.base.garder_vendeur(vendeur_id, vendeur.avis, vendeur.note)
        return vendeur
