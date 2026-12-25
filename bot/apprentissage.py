"""Ce que le bot retient quand tu ignores une annonce.

Des règles simples et visibles, que l'on peut annuler : pas de devinette cachée.
"""
import re

from .requete import comprendre
from .scoring import ORDRE_ETATS, contient_mot, normaliser

MOTS_VIDES = set("avec pour sans dans des les une aux sur par the and for with neuf neuve bon bonne "
                 "tres etat taille size homme femme men women mens womens marque comme jamais porte "
                 "portee authentique original vintage".split())
RE_TAILLE = re.compile(r"x{0,3}[sml]|[wlt]?\d+")


def ecartee(annonce, recherche, vendeurs: set[str], ignorees: set[tuple[str, str]]) -> bool:
    """L'annonce contredit-elle quelque chose que tu as déjà dit ?"""
    if annonce.vendeur and (annonce.vendeur in vendeurs
                            or (annonce.vendeur, normaliser(annonce.titre)) in ignorees):
        return True  # vendeur masqué, ou même article remis en ligne
    plafond = recherche.filtres.get("plafond")
    if plafond and annonce.prix > plafond:
        return True
    return any(contient_mot(annonce.titre, m) for m in recherche.filtres.get("mots", []))


def mots_a_eviter(titre: str, marque: str, texte: str, maximum: int = 6) -> list[str]:
    """Les mots du titre qui distinguent cette annonce de ce que tu cherches."""
    return mots_distinctifs(titre, f"{marque} {comprendre(texte).texte}")[:maximum]


def mots_distinctifs(titre: str, connus: str) -> list[str]:
    """Les mots du titre qui apportent quelque chose, en dehors de ceux déjà connus."""
    mots = []
    for m in normaliser(titre).split():
        if (len(m) > 2 and m not in MOTS_VIDES and m not in mots and not RE_TAILLE.fullmatch(m)
                and not contient_mot(connus, m)):
            mots.append(m)
    return mots


def plafonds(prix: float) -> list[int]:
    """Trois maximums à proposer, sous le prix de l'annonce jugée trop chère."""
    pas = 5 if prix > 25 else 1
    valeurs = {int(prix * part // pas * pas) for part in (0.9, 0.75, 0.5)}
    return sorted((v for v in valeurs if 0 < v < prix), reverse=True)


def etat_au_dessus(etat: str) -> str | None:
    if etat not in ORDRE_ETATS[1:]:
        return None
    return ORDRE_ETATS[ORDRE_ETATS.index(etat) - 1]
