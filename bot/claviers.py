"""Boutons Telegram. Uniquement la mise en page : aucune décision, aucun appel réseau.

Chaque bouton porte une courte étiquette (64 octets maximum) lue par conversation.py :
  a:<action>:<annonce>[:<valeur>]   boutons sous une alerte
  q:<dialogue>:<question>:<valeur>  réponse à une question
  r:<action>:<recherche>            gérer une recherche
  m:<action>                        divers
"""
import re
from dataclasses import dataclass

from .scoring import normaliser

NOUVELLE = "Nouvelle recherche"
LISTE = "Mes recherches"
FAVORIS = "Mes favoris"
VERIFIER = "Vérifier maintenant"
PAUSE = "Mettre en pause"
REPRISE = "Relancer les alertes"
ARNAQUES = "Anti-arnaques"
AIDE = "Aide"

# Bouton du menu -> commande équivalente. Lire avec commande_du_menu, qui accepte aussi les
# anciens boutons à émoticônes encore affichés sur un téléphone.
MENU = {NOUVELLE: "/cherche", LISTE: "/liste", FAVORIS: "/favoris", VERIFIER: "/maintenant",
        PAUSE: "/pause", REPRISE: "/reprise", ARNAQUES: "/arnaques", AIDE: "/aide"}


def commande_du_menu(texte: str) -> str:
    return MENU.get(re.sub(r"^\W+", "", texte), texte)


@dataclass
class Reponse:
    """Ce que le bot doit afficher après un message ou un appui sur un bouton."""
    texte: str = ""
    clavier: dict | None = None
    remplace: bool = False  # modifie le message du bouton au lieu d'en envoyer un nouveau
    bulle: str = ""         # petit texte affiché brièvement en haut de l'écran


def bouton(texte: str, etiquette: str) -> dict:
    return {"text": texte, "callback_data": etiquette}


def lien(texte: str, url: str) -> dict:
    return {"text": texte, "url": url}


def copier(texte: str, contenu: str) -> dict:
    return {"text": texte, "copy_text": {"text": contenu[:256]}}  # limite de Telegram


def lignes(*rangees) -> dict:
    return {"inline_keyboard": [list(r) for r in rangees if r]}


def par_rangees(boutons: list[dict], largeur: int) -> list[list[dict]]:
    return [boutons[i:i + largeur] for i in range(0, len(boutons), largeur)]


def menu(en_pause: bool) -> dict:
    """Menu toujours visible sous la zone de texte."""
    return {"keyboard": [[{"text": NOUVELLE}, {"text": LISTE}],
                         [{"text": FAVORIS}, {"text": VERIFIER}],
                         [{"text": ARNAQUES}, {"text": REPRISE if en_pause else PAUSE}],
                         [{"text": AIDE}]],
            "resize_keyboard": True, "is_persistent": True}


def alerte(annonce_id: int, favori: bool = False) -> dict:
    return lignes(
        [bouton("Dans tes favoris" if favori else "Intéressé", f"a:oui:{annonce_id}"),
         bouton("Ignorer", f"a:non:{annonce_id}")],
        [bouton("Moins cher", f"a:offre:{annonce_id}"),
         bouton("Autre taille", f"a:taille:{annonce_id}")])


def voir(rid: int, affaires: int, autres: int) -> list[list[dict]]:
    return [[bouton("Voir les bonnes affaires", f"r:annonces:{rid}")] if affaires else [],
            [bouton("Voir les autres annonces", f"r:autres:{rid}")] if autres else []]


def regler(rid: int, affaires: int = 0, autres: int = 0) -> dict:
    return lignes(*voir(rid, affaires, autres),
                  [bouton("Régler cette recherche", f"r:voir:{rid}")])


# --- tailles
TAILLES = {
    "lettres": ("XS à XXL", ["XS", "S", "M", "L", "XL", "XXL"]),
    "pantalons": ("W28 à W38", [f"W{n}" for n in (28, 29, 30, 31, 32, 33, 34, 36, 38)]),
    "chiffres": ("34 à 56", [str(n) for n in range(34, 57, 2)]),
    "chaussures": ("Chaussures", "36 36.5 37 37.5 38 38.5 39 40 40.5 41 42 42.5 43 44 44.5 45 "
                                    "46".split()),
}
RE_PANTALON = re.compile(r"\b(jeans?|pantalons?|chinos?|shorts?|levis)\b")
RE_CHAUSSURES = re.compile(
    r"\b(chaussures?|baskets?|sneakers?|mocassins?|bottes?|bottines?|boots?|chelsea|sandales?|"
    r"ballerines?|derby|derbies|loafers?)\b")


def categorie(texte: str, taille: str = "") -> str:
    """Tailles à proposer d'abord, d'après l'article et la taille affichée sur l'annonce."""
    if re.search(r"\bw ?\d{2}\b", taille.lower()):
        return "pantalons"
    propre = normaliser(texte)
    if RE_CHAUSSURES.search(propre):
        return "chaussures"
    if re.search(r"\b(xs|s|m|l|x+l)\b", taille.lower()):
        return "lettres"
    if RE_PANTALON.search(propre):
        return "pantalons"
    return "chiffres" if re.match(r"\d{2}\b", taille) else "lettres"


def tailles(cat: str, prefixe: str, choisies: list[str] = ()) -> list[list[dict]]:
    """Une grille de tailles, puis de quoi passer aux autres familles de tailles."""
    valeurs = TAILLES[cat][1]
    grille = par_rangees([bouton(("✓ " if v in choisies else "") + v.replace(".", ","),
                                 f"{prefixe}:+{v}") for v in valeurs],
                         3 if len(valeurs) <= 9 else 4 if len(valeurs) <= 12 else 5)
    autres = [bouton(nom, f"{prefixe}:={c}") for c, (nom, _) in TAILLES.items() if c != cat]
    return [*grille, autres]
