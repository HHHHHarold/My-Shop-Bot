"""Comprendre le texte libre d'une recherche.

« Cherche teechirt Cardigans Universal Works » -> t-shirt OU cardigan, de Universal Works.
Les types de vêtement sont reconnus malgré les fautes, les pluriels et quelques langues ;
les autres mots (marque, modèle) restent tous obligatoires.
"""
import difflib
import re
from dataclasses import dataclass

from .scoring import correspond, normaliser

# Nom utilisé pour chercher sur Vinted -> mots acceptés dans la marque ou le titre.
TYPES = {
    "t-shirt": ["t shirt", "t shirts", "tshirt", "tshirts", "tee shirt", "tee shirts",
                "teeshirt", "teeshirts", "tee", "camiseta", "maglietta"],
    "cardigan": ["cardigan", "cardigans", "gilet", "gilets", "strickjacke", "vest"],
    "pull": ["pull", "pulls", "pullover", "sweater", "jumper", "tricot", "maglione", "jersey"],
    "sweat": ["sweat", "sweats", "sweatshirt", "sweatshirts", "hoodie", "hoodies"],
    "chemise": ["chemise", "chemises", "camicia", "camisa", "hemd", "overshirt", "surchemise"],
    "polo": ["polo", "polos"],
    "veste": ["veste", "vestes", "jacket", "jackets", "jacke", "giacca", "chaqueta", "blouson",
              "blousons"],
    "manteau": ["manteau", "manteaux", "coat", "mantel", "cappotto", "abrigo", "parka"],
    "pantalon": ["pantalon", "pantalons", "trousers", "pants", "chino", "chinos", "hose",
                 "pantaloni"],
    "jean": ["jean", "jeans", "denim"],
    "short": ["short", "shorts", "bermuda"],
    "robe": ["robe", "robes", "dress", "kleid", "vestito", "vestido"],
    "jupe": ["jupe", "jupes", "skirt", "rock", "gonna", "falda"],
}
# Marques dont le nom contient un type de vêtement : on n'y touche pas.
MARQUES_PIEGES = ["polo ralph lauren", "jean paul gaultier", "jean louis scherrer"]

_TYPE_DU_MOT = {mot: nom for nom, mots in TYPES.items() for mot in mots}
# Mots tapés trop ambigus (marques, modèles) : acceptés dans un titre, pas dans une recherche.
for _mot in ("rock", "vest", "hose", "jersey", "tee"):
    del _TYPE_DU_MOT[_mot]

RE_DEBUT = re.compile(
    r"^\s*(?:(?:je\s+)?(?:re)?cherche[rsz]?|(?:je\s+)?(?:veux|voudrais)|trouve[rsz]?(?:[\s-]moi)?)\b"
    r"[\s:,]*", re.IGNORECASE)
RE_ARTICLE = re.compile(r"^\s*(?:un|une|des)\s+", re.IGNORECASE)
RE_TSHIRT = re.compile(r"\b(?:t|tee)[\s-]?shirts?\b", re.IGNORECASE)


@dataclass
class Variante:
    """Une requête à envoyer à Vinted, et de quoi vérifier les annonces reçues."""
    texte: str
    reste: str
    type: str | None = None

    def correspond(self, annonce) -> bool:
        if not correspond(annonce, self.reste):
            return False
        if self.type is None:
            return True
        cible = f" {normaliser(f'{annonce.marque} {annonce.titre}')} "
        return any(f" {mot} " in cible for mot in TYPES[self.type])


@dataclass
class Requete:
    types: list[str]
    reste: str

    @property
    def texte(self) -> str:
        return " ".join(x for x in (" ou ".join(self.types), self.reste) if x)

    def variantes(self) -> list[Variante]:
        if not self.types:
            return [Variante(self.reste, self.reste)] if self.reste else []
        return [Variante(f"{t} {self.reste}".strip(), self.reste, t) for t in self.types]


def _type_du_mot(mot: str) -> str | None:
    mot = normaliser(mot)
    if mot in _TYPE_DU_MOT:
        return _TYPE_DU_MOT[mot]
    if len(mot) < 6:  # trop court pour deviner une faute de frappe
        return None
    proches = difflib.get_close_matches(mot, _TYPE_DU_MOT, n=1, cutoff=0.85)
    return _TYPE_DU_MOT[proches[0]] if proches else None


def comprendre(texte: str) -> Requete:
    texte = RE_ARTICLE.sub("", RE_DEBUT.sub("", texte)).strip()
    if any(m in normaliser(texte) for m in MARQUES_PIEGES):
        return Requete([], texte)
    types, reste = [], []
    for mot in re.split(r"[\s,;/+]+", RE_TSHIRT.sub("t-shirt", texte)):
        type_ = _type_du_mot(mot)
        if type_ is None:
            reste.append(mot)
        elif type_ not in types:
            types.append(type_)
    if types:  # « t-shirts et cardigans » : la liaison n'est pas un mot à chercher
        reste = [m for m in reste if m.lower() not in ("et", "ou")]
    return Requete(types, " ".join(m for m in reste if m))
