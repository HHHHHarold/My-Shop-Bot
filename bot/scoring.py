"""Score simple : prix de l'annonce comparé au prix médian des annonces comparables.

Les comparables (même marque, même type d'article, si possible même modèle) sont choisis
par marche.py. Les annonces vendues et la note du vendeur viendront dans une étape suivante.
"""
import re
import unicodedata
from dataclasses import dataclass, field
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
    reference: str = ""    # à quoi le prix a été comparé, en clair
    vendeur: str = ""      # étoiles et nombre d'avis, en clair
    prudence: list[str] = field(default_factory=list)

    @property
    def interessante(self) -> bool:
        return bool(self.raisons)


def evaluer(annonce: Annonce, comparables: list[Annonce], reglages: dict,
            etats_bonus: dict, reference: str = "") -> Evaluation | None:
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

    return Evaluation(annonce, prix_marche, cout, remise, marge, offre, score, raisons,
                      f"{len(autres)} annonces de {reference}" if reference else "")


def message_negociation(titre: str, offre: float) -> str:
    """Tient en 256 caractères, la limite du bouton « copier » de Telegram."""
    titre = titre if len(titre) <= 90 else titre[:89].rstrip() + "…"
    return (f"Bonjour, votre article « {titre} » m'intéresse beaucoup. "
            f"Accepteriez-vous {offre:.0f} € ? "
            "Je peux payer tout de suite. Merci et bonne journée !")


def offres(prix: float) -> list[int]:
    """Trois offres possibles, de la plus douce à la plus basse (- 10, 20 et 30 %)."""
    valeurs = {round(prix * (1 - r)) for r in (0.10, 0.20, 0.30)}
    return sorted((v for v in valeurs if 0 < v < prix), reverse=True)


ORDRE_ETATS = ["Neuf avec étiquette", "Neuf sans étiquette", "Très bon état", "Bon état",
               "Satisfaisant"]


def normaliser(texte: str) -> str:
    texte = unicodedata.normalize("NFKD", texte.lower())
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", texte.replace("'", "")).strip()


def _formes(mot: str) -> set[str]:
    """« work » et « works » se valent : un s final oublié ne doit pas tout bloquer."""
    if len(mot) < 4:
        return {mot}
    return {mot, mot + "s", mot.removesuffix("s")}


def correspond(annonce: Annonce, texte: str) -> bool:
    """Tous les mots de la recherche (« barbour beaufort ») doivent figurer
    dans la marque ou le titre de l'annonce."""
    cible = " " + normaliser(f"{annonce.marque} {annonce.titre}") + " "
    mots = [m for m in normaliser(texte).split() if len(m) > 1]
    return all(any(f" {f} " in cible for f in _formes(m)) for m in mots)


def contient_mot(texte: str, mot: str) -> bool:
    cible = f" {normaliser(texte)} "
    return any(f" {f} " in cible for f in _formes(normaliser(mot)))


def etat_suffisant(etat: str, etat_min: str) -> bool:
    if not etat_min or etat not in ORDRE_ETATS or etat_min not in ORDRE_ETATS:
        return True
    return ORDRE_ETATS.index(etat) <= ORDRE_ETATS.index(etat_min)


def sans_marche(annonce: Annonce, reglages: dict) -> Evaluation:
    """Évaluation minimale, quand il n'y a pas assez d'annonces pour connaître le marché."""
    port = reglages.get("frais_port_estimes", 5.0)
    offre = round(annonce.prix * (1 - reglages.get("remise_offre", 0.15)))
    return Evaluation(annonce, 0.0, annonce.prix_total + port, 0.0, 0.0, offre, 0.0, [])


def decider(annonce: Annonce, comparables: list[Annonce], prix_max: float | None,
            reglages: dict, etats_bonus: dict, reference: str = "") -> Evaluation | None:
    """Renvoie l'évaluation si l'annonce mérite une alerte, sinon None.

    Avec un prix maximum : toute annonce sous ce prix est signalée.
    Sans prix maximum : seulement les vraies bonnes affaires (remise ou marge)."""
    ev = evaluer(annonce, comparables, reglages, etats_bonus, reference)
    if prix_max:
        if annonce.prix > prix_max:
            return None
        ev = ev or sans_marche(annonce, reglages)
        ev.raisons.insert(0, f"sous ton prix max de {prix_max:.0f} €")
        return ev
    return ev if ev and ev.interessante else None
