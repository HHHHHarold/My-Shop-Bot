"""Score simple : prix de l'annonce comparé au prix médian des annonces comparables.

Première version : les comparables sont les autres annonces de la même recherche
(même marque, même type d'article). Les annonces vendues et la note du vendeur
viendront dans une étape suivante.
"""
from dataclasses import dataclass
from statistics import median

from .collecte import Annonce


@dataclass
class Evaluation:
    annonce: Annonce
    prix_marche: float
    cout_total: float      # prix + protection acheteur + port estimé
    remise: float          # part sous le prix du marché (0.3 = 30 %)
    marge_revente: float   # prix du marché - coût total
    offre_conseillee: float
    score: float
    raisons: list[str]

    @property
    def interessante(self) -> bool:
        return bool(self.raisons)


def evaluer(annonce: Annonce, comparables: list[Annonce], reglages: dict,
            etats_bonus: dict) -> Evaluation | None:
    """Renvoie None quand il n'y a pas assez de comparables pour juger."""
    autres = [c.prix for c in comparables if c.id != annonce.id and c.prix > 0]
    if len(autres) < reglages.get("min_comparables", 5) or annonce.prix <= 0:
        return None

    prix_marche = median(autres)
    port = reglages.get("frais_port_estimes", 5.0)
    cout = annonce.prix_total + port
    remise = (prix_marche - annonce.prix) / prix_marche
    marge = prix_marche - cout
    offre = round(annonce.prix * (1 - reglages.get("remise_offre", 0.15)))

    score = round(remise * 100 + etats_bonus.get(annonce.etat, 0), 1)

    raisons = []
    if remise >= reglages.get("seuil_remise", 0.30):
        raisons.append(f"{remise:.0%} sous le prix du marché")
    if marge >= reglages.get("seuil_marge_revente", 30.0):
        raisons.append(f"revente possible, marge ≈ {marge:.0f} €")

    return Evaluation(annonce, prix_marche, cout, remise, marge, offre, score, raisons)


def message_negociation(ev: Evaluation) -> str:
    return (f"Bonjour, votre {ev.annonce.titre} m'intéresse beaucoup. "
            f"Accepteriez-vous {ev.offre_conseillee:.0f} € ? "
            "Je peux payer tout de suite. Merci et bonne journée !")
