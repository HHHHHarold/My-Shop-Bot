"""Prix habituel : comparer ce qui est comparable.

Une paire de chaussettes Margiela se compare à des chaussettes Margiela, pas à des sacs. Le
bot reconnaît le type d'article dans le titre, puis demande au besoin à Vinted d'autres
annonces de la même marque et du même type. Dans le doute, il ne donne pas de prix habituel.
"""
import logging
from collections import Counter

from .apprentissage import mots_distinctifs
from .collecte import ErreurCollecte
from .requete import TYPES
from .scoring import contient_mot, normaliser

log = logging.getLogger(__name__)

# Types reconnus dans un titre, en plus de ceux que l'on peut demander dans une recherche.
AUTRES_TYPES = {
    "chaussettes": "chaussette chaussettes socks sock socken calze calcetines",
    "parfum": "parfum parfums perfume fragrance cologne|eau de toilette|eau de parfum|edt|edp",
    "baskets": "basket baskets sneaker sneakers tennis trainers|low top|high top|running",
    "bottes": "botte bottes bottine bottines boots boot stiefel stivali botas chelsea",
    "mocassins": "mocassin mocassins loafer loafers mocassini derby derbies richelieu",
    "sandales": "sandale sandales sandals sandal mule mules claquettes tongs espadrilles",
    "ballerines": "ballerine ballerines ballerina babies|mary jane|ballet flats",
    "escarpins": "escarpin escarpins pumps heels talons",
    "chaussures": "chaussure chaussures shoes shoe schuhe scarpe zapatos",
    "sac": "sac sacs bag bags pochette tote cabas borsa bolso tasche backpack clutch besace",
    "portefeuille": "portefeuille wallet|porte cartes|porte carte|card holder|porte monnaie",
    "ceinture": "ceinture ceintures belt",
    "écharpe": "echarpe foulard scarf cheche etole schal",
    "bonnet": "bonnet beanie casquette cap chapeau bob hat",
    "gants": "gants gloves mitaines",
    "bijou": "bague ring collier necklace bracelet earrings bijou boucles pendentif broche",
    "lunettes": "lunettes sunglasses glasses",
    "montre": "montre watch",
    "cravate": "cravate tie",
    "maillot de bain": "maillot swimsuit bikini",
    "combinaison": "combinaison jumpsuit salopette combishort",
    "costume": "costume suit smoking",
    "blazer": "blazer blazers",
    "doudoune": "doudoune doudounes puffer",
    "trench": "trench imper impermeable",
    "débardeur": "debardeur marcel|tank top|tank",
    "top": "top tops blouse haut bustier body",
    "leggings": "legging leggings jogging joggings|jogger|joggers",
    "chemise": "shirt shirts",
    "sweat": "sweat shirt",
}
# Trop ambigus dans un titre français : musique, tissu, matière, pantalon allemand.
AMBIGUS = {"rock", "jersey", "hose", "denim"}
PLURIELS = {"sac": "sacs", "parfum": "parfums", "écharpe": "écharpes", "bonnet": "bonnets",
            "bijou": "bijoux", "maillot de bain": "maillots de bain", "manteau": "manteaux",
            "trench": "trenchs"}
# Ces mots ne disent rien du modèle.
SANS_INTERET = set("noir noire black blanc blanche white bleu bleue blue navy marine rouge red vert "
                   "verte green gris grise grey gray beige marron brown rose pink jaune yellow "
                   "orange violet purple ecru creme cream camel kaki bordeaux multicolore paire lot "
                   "tres super superbe magnifique beau belle joli jolie style neufs neuves new nwt "
                   "used etiquette rare made italy france maison paris fit slim col manche manches "
                   "longue longues courte courtes long sleeve logo".split())

BUDGET = 6           # requêtes de prix par recherche et par passage, pour ménager Vinted
ASSEZ = 12           # au-delà, les annonces déjà lues suffisent
FRAICHEUR_H = 24     # un prix habituel est redemandé au plus une fois par jour


def _mots_des_types() -> dict[str, str]:
    mots = {m: nom for nom, liste in TYPES.items() for m in liste if m not in AMBIGUS}
    for nom, liste in AUTRES_TYPES.items():
        # Les expressions de plusieurs mots sont séparées par « | ».
        premiers, *expressions = liste.split("|")
        entrees = [premiers] if nom == "sweat" else premiers.split()
        mots.update((m, nom) for m in [*entrees, *expressions])
    return mots


MOTS_DES_TYPES = _mots_des_types()


def type_article(titre: str, marque: str = "") -> str | None:
    """« Chaussettes Tabi Maison Margiela » -> chaussettes. None si le titre ne le dit pas."""
    texte = f" {normaliser(titre)} "
    if marque:  # « Polo Ralph Lauren » est une marque, pas un polo
        texte = texte.replace(f" {normaliser(marque)} ", "  ")
    mots = texte.replace(" top etat ", " ").split()
    trouves, i = [], 0
    while i < len(mots):
        for n in (3, 2, 1):
            nom = MOTS_DES_TYPES.get(" ".join(mots[i:i + n]))
            if nom and i + n <= len(mots):
                trouves.append((i, nom))
                i += n - 1
                break
        i += 1
    if len({nom for _, nom in trouves}) > 1:  # « chaussures » cède la place à plus précis
        trouves = [t for t in trouves if t[1] != "chaussures"]
    if not trouves:
        return None
    position, nom = trouves[0]
    # « Jean jacket » est une veste ; « veste en jean » aussi, son premier mot suffit.
    if nom == "jean" and len(trouves) > 1 and trouves[1][0] == position + 1:
        nom = trouves[1][1]
    return nom


def _pluriel(nom: str) -> str:
    return PLURIELS.get(nom) or (nom if nom.endswith("s") else nom + "s")


class Marche:
    """Trouve les annonces auxquelles comparer un prix, pendant une recherche."""

    def __init__(self, base, client, minimum: int = 5):
        self.base, self.client, self.minimum = base, client, minimum
        self.budget = BUDGET
        self.erreur: ErreurCollecte | None = None

    def comparables(self, annonce, variante, lues: list) -> tuple[list, str]:
        """Renvoie les annonces semblables et leur description, ou ([], "") dans le doute."""
        marque = normaliser(annonce.marque)
        if not marque:
            return [], ""
        meme_marque = [a for a in lues if normaliser(a.marque) == marque]
        nom = type_article(annonce.titre, annonce.marque)
        if nom is None:
            return self._sans_type(annonce, variante, meme_marque)

        semblables = {a.id: a for a in meme_marque if type_article(a.titre, a.marque) == nom}
        if len(semblables) < ASSEZ:
            semblables |= {a.id: a for a in self._chercher(nom, annonce.marque)}
        semblables.pop(annonce.id, None)
        return self._affiner(annonce, nom, list(semblables.values()))

    def _sans_type(self, annonce, variante, meme_marque) -> tuple[list, str]:
        """Titre sans type (« Barbour Beaufort ») : comparable seulement si la recherche vise
        un modèle précis et que ses résultats sont presque tous du même type."""
        marque = normaliser(annonce.marque).split()
        if all(m in marque for m in normaliser(variante.reste).split()):
            return [], ""
        types = Counter(type_article(a.titre, a.marque) for a in meme_marque)
        types.pop(None, None)
        principal, nombre = types.most_common(1)[0] if types else (None, 0)
        if nombre < 0.8 * types.total():
            return [], ""
        return ([a for a in meme_marque if a.id != annonce.id
                 and type_article(a.titre, a.marque) in (None, principal)], variante.reste)

    def _affiner(self, annonce, nom: str, semblables: list) -> tuple[list, str]:
        """Resserre sur le modèle (« Tabi », « Replica ») dès qu'il y a assez d'annonces."""
        description, choix = f"{_pluriel(nom)} {annonce.marque}", semblables
        for mot in mots_distinctifs(annonce.titre, annonce.marque):
            if mot in SANS_INTERET or mot in MOTS_DES_TYPES:
                continue
            groupe = [a for a in semblables if contient_mot(a.titre, mot)]
            if self.minimum <= len(groupe) < len(choix):
                choix, description = groupe, f"{_pluriel(nom)} {annonce.marque} « {mot} »"
        return choix, description

    def _chercher(self, nom: str, marque: str) -> list:
        cle = f"{nom}|{normaliser(marque)}"
        connues = self.base.marche(cle, FRAICHEUR_H)
        if connues is not None:
            return connues
        if self.budget <= 0 or self.erreur:
            return []
        self.budget -= 1
        try:
            lues = self.client.rechercher(f"{nom} {marque}", 96)
        except ErreurCollecte as e:
            log.warning("Prix habituel non lu : %s", e)
            self.erreur = e
            return []
        trouvees = [a for a in lues if normaliser(a.marque) == normaliser(marque)
                    and type_article(a.titre, a.marque) == nom]
        self.base.garder_marche(cle, trouvees)
        return trouvees
