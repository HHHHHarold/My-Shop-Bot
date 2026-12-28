"""Prix habituel : comparer ce qui est comparable.

Une paire de chaussettes Margiela se compare à des chaussettes Margiela, pas à des sacs. Le
bot reconnaît le type d'article dans le titre, puis demande au besoin à Vinted d'autres
annonces de la même marque et du même type.

Un groupe d'annonces ne donne un prix habituel que s'il est fiable (voir fiabiliser). Dans le
doute, il n'y a pas de prix habituel, donc pas d'alerte.
"""
import logging
import re
from collections import Counter
from functools import lru_cache
from statistics import median, quantiles

from .apprentissage import mots_distinctifs
from .collecte import ErreurCollecte
from .confiance import a_part
from .requete import TYPES
from .scoring import ORDRE_ETATS, contient_mot, normaliser

log = logging.getLogger(__name__)

# Types reconnus dans un titre, en plus de ceux que l'on peut demander dans une recherche.
AUTRES_TYPES = {
    "chaussettes": "chaussette chaussettes socks sock socken calze calcetines",
    "parfum": "parfum parfums perfume fragrance cologne|eau de toilette|eau de parfum|edt|edp",
    # « running » seul ne dit rien : gants, short et casquette de course le portent aussi.
    "baskets": "basket baskets sneaker sneakers tennis trainers|low top|high top"
               "|chaussure de running|chaussures de running|chaussure running"
               "|chaussures running|running shoes|running shoe",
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
    "bonnet": "bonnet bonnets beanie",
    "casquette": "casquette casquettes cap caps",
    "chapeau": "chapeau chapeaux bob hat|bucket hat",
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
    "débardeur": "debardeur marcel singlet|tank top|tank",
    "top": "top tops blouse haut bustier body",
    "leggings": "legging leggings tights collant jogging joggings|jogger|joggers",
    "chemise": "shirt shirts",
    "veste": "windbreaker anorak|coupe vent",
    "sweat": "sweat shirt",
}
# Une pièce détachée n'est pas une veste, même si son titre en nomme une. « Capuche Barbour pour
# veste » commence par ce mot, « Veste Barbour avec capuche » non.
PIECES = {m: nom for nom, mots in {
    "capuche": "capuche hood", "doublure": "doublure liner", "housse": "housse",
    "cire": "cire", "boutons": "bouton boutons buttons"}.items() for m in mots.split()}
RE_CHIEN = re.compile(r" (pour chiens?|chiens?|dogs?) ")
# Trop ambigus dans un titre français : musique, tissu, matière, pantalon allemand.
AMBIGUS = {"rock", "jersey", "hose", "denim"}
PLURIELS = {"sac": "sacs", "parfum": "parfums", "écharpe": "écharpes", "bonnet": "bonnets",
            "chapeau": "chapeaux", "bijou": "bijoux", "maillot de bain": "maillots de bain", "manteau": "manteaux",
            "trench": "trenchs"}
# Ces mots ne disent rien du modèle.
SANS_INTERET = set("noir noire black blanc blanche white bleu bleue blue navy marine rouge red vert "
                   "verte green gris grise grey gray beige marron brown rose pink jaune yellow "
                   "orange violet purple ecru creme cream camel kaki bordeaux multicolore paire lot "
                   "tres super superbe magnifique beau belle joli jolie style neufs neuves new nwt "
                   "used etiquette rare made italy france maison paris fit slim col manche manches "
                   "longue longues courte courtes long sleeve logo".split())

BUDGET = 6           # requêtes de prix par recherche et par passage, pour ménager Vinted
ASSEZ = 25           # au-delà, les annonces déjà lues suffisent
ASSEZ_MODELE = 12    # pour un modèle précis
FRAICHEUR_H = 24     # un prix habituel est redemandé au plus une fois par jour
MIN_TYPE = 8         # annonces nécessaires pour tout un type d'article
MIN_MODELE = 5       # et pour un modèle précis
MODELE_REPETE = 3    # un mot vu dans autant de titres de la marque désigne sans doute un modèle
PAR_VENDEUR = 2      # un vendeur ne fait pas le marché à lui seul
ABERRANT = 3         # on écarte les prix 3 fois au-dessus ou au-dessous du prix médian
PEU = 5              # marque rare : moins d'annonces suffisent si leurs prix se ressemblent
DISPERSION_PEU = 1.5
DISPERSION_MAX = 2.5  # au-delà, le groupe mélange des articles trop différents
RE_ENFANT = re.compile(r"\b(ans|mois|years|months)\b", re.IGNORECASE)


def _mots_des_types() -> dict[str, str]:
    mots = {m: nom for nom, liste in TYPES.items() for m in liste if m not in AMBIGUS}
    for nom, liste in AUTRES_TYPES.items():
        # Les expressions de plusieurs mots sont séparées par « | ».
        premiers, *expressions = liste.split("|")
        entrees = [premiers] if nom == "sweat" else premiers.split()
        mots.update((m, nom) for m in [*entrees, *expressions])
    return mots


MOTS_DES_TYPES = _mots_des_types()


@lru_cache(maxsize=50_000)
def type_article(titre: str, marque: str = "") -> str | None:
    """« Chaussettes Tabi Maison Margiela » -> chaussettes. None si le titre ne le dit pas."""
    texte = f" {normaliser(titre)} "
    if marque:  # « Polo Ralph Lauren » est une marque, pas un polo
        texte = texte.replace(f" {normaliser(marque)} ", "  ")
    mots = texte.replace(" top etat ", " ").split()
    if RE_CHIEN.search(texte):
        return "manteau pour chien"
    if mots and mots[0] in PIECES:
        return PIECES[mots[0]]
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


def _classe(etat: str) -> int:
    """0 : neuf, 1 : porté en bon ou très bon état, 2 : usé."""
    if etat not in ORDRE_ETATS:
        return 1
    return (0, 0, 1, 1, 2)[ORDRE_ETATS.index(etat)]


def dispersion(annonces: list) -> float:
    """Écart entre le quart le moins cher et le quart le plus cher."""
    bas, _, haut = quantiles([a.prix for a in annonces], n=4, method="inclusive")
    return haut / bas


def fiabiliser(annonce, groupe: list, minimum: int) -> list:
    """Ne garde que des annonces vraiment comparables, ou rien si le résultat n'est pas sûr."""
    enfant = bool(RE_ENFANT.search(annonce.taille))
    par_vendeur: Counter = Counter()
    gardees = []
    for a in groupe:
        if a.id == annonce.id or a.prix <= 0 or bool(RE_ENFANT.search(a.taille)) != enfant \
                or a_part(a.titre):
            continue
        if a.vendeur_id:
            par_vendeur[a.vendeur_id] += 1
            if par_vendeur[a.vendeur_id] > PAR_VENDEUR:
                continue
        gardees.append(a)

    # Un article porté ne se compare pas à du neuf, qui le ferait paraître bradé. L'inverse
    # est sans danger : au pire, une bonne affaire neuve passe inaperçue.
    classe = _classe(annonce.etat)
    memes = [a for a in gardees if _classe(a.etat) == classe]
    au_moins = [a for a in gardees if _classe(a.etat) >= classe]
    return (_homogene(memes if len(memes) >= minimum else au_moins, minimum, DISPERSION_MAX)
            or _homogene(memes, PEU, DISPERSION_PEU))


def _homogene(annonces: list, minimum: int, ecart_max: float) -> list:
    """Ces annonces sans les prix aberrants, ou rien s'il en reste trop peu ou trop mélangées."""
    if len(annonces) < minimum:
        return []
    milieu = median(a.prix for a in annonces)
    gardees = [a for a in annonces if milieu / ABERRANT <= a.prix <= milieu * ABERRANT]
    if len(gardees) < minimum or dispersion(gardees) > ecart_max:
        return []
    return gardees


def _pluriel(nom: str) -> str:
    return PLURIELS.get(nom) or (nom if nom.endswith("s") else nom + "s")


def _d_un_seul_type(annonces: list, connus: int = 0) -> list:
    """Ces annonces sans celles d'un autre type, ou rien si les types sont trop mélangés.
    connus : nombre de titres qui doivent nommer ce type pour que l'on soit sûr."""
    types = Counter(type_article(a.titre, a.marque) for a in annonces)
    types.pop(None, None)
    principal, nombre = types.most_common(1)[0] if types else (None, 0)
    if nombre < max(connus, 0.8 * types.total()):
        return []
    return [a for a in annonces if type_article(a.titre, a.marque) in (None, principal)]


class Marche:
    """Trouve les annonces auxquelles comparer un prix, pendant une recherche."""

    def __init__(self, base, client, budget: int = BUDGET):
        self.base, self.client = base, client
        self.budget = budget
        self._lus: dict[str, list] = {}  # évite de relire la base pour chaque annonce
        self.erreur: ErreurCollecte | None = None

    def comparables(self, annonce, variante, lues: list) -> tuple[list, str]:
        """Renvoie les annonces semblables et leur description, ou ([], "") dans le doute."""
        marque = normaliser(annonce.marque)
        if not marque or a_part(annonce.titre):
            return [], ""
        meme_marque = [a for a in lues if normaliser(a.marque) == marque]
        nom = type_article(annonce.titre, annonce.marque)
        if nom is None:
            return self._sans_type(annonce, variante, meme_marque)

        semblables = {a.id: a for a in meme_marque if type_article(a.titre, a.marque) == nom}
        if len(semblables) < ASSEZ:
            semblables |= {a.id: a for a in self._chercher(nom, annonce.marque)}
        return self._affiner(annonce, nom, list(semblables.values()))

    def _sans_type(self, annonce, variante, meme_marque) -> tuple[list, str]:
        """Titre sans type (« Barbour Beaufort ») : comparable seulement si la recherche ou le
        titre nomme un modèle, et que ce modèle est presque toujours du même type."""
        marque = normaliser(annonce.marque).split()
        if all(m in marque for m in normaliser(variante.reste).split()):
            return self._par_modele(annonce, meme_marque)
        return fiabiliser(annonce, _d_un_seul_type(meme_marque), MIN_TYPE), variante.reste

    def _par_modele(self, annonce, meme_marque: list) -> tuple[list, str]:
        """Recherche sur la marque seule : le titre « Barbour Bedale » se compare aux Bedale."""
        resultat, meilleure = ([], ""), float("inf")
        for mot in mots_distinctifs(annonce.titre, annonce.marque):
            if mot in SANS_INTERET or mot in MOTS_DES_TYPES:
                continue
            groupe = [a for a in meme_marque if contient_mot(a.titre, mot)]
            if len(groupe) < MODELE_REPETE:
                continue
            if len(groupe) < ASSEZ_MODELE:
                lues = {a.id: a for a in groupe}
                lues |= {a.id: a for a in self._chercher_modele(mot, annonce.marque)}
                groupe = list(lues.values())
            groupe = fiabiliser(annonce, _d_un_seul_type(groupe, connus=2), MIN_TYPE)
            if groupe and dispersion(groupe) < meilleure:
                meilleure = dispersion(groupe)
                resultat = groupe, f"{annonce.marque} « {mot} »"
        return resultat

    def _affiner(self, annonce, nom: str, semblables: list) -> tuple[list, str]:
        """Tout le type d'article, ou un modèle précis (« Tabi », « Replica ») si ses prix sont
        plus homogènes : c'est le signe que le mot désigne bien un modèle."""
        description = f"{_pluriel(nom)} {annonce.marque}"
        choix = fiabiliser(annonce, semblables, MIN_TYPE)
        meilleure = dispersion(choix) if choix else float("inf")
        resultat = choix, description
        for mot in mots_distinctifs(annonce.titre, annonce.marque):
            if mot in SANS_INTERET or mot in MOTS_DES_TYPES:
                continue
            groupe = fiabiliser(annonce, [a for a in semblables if contient_mot(a.titre, mot)],
                                MIN_MODELE)
            if groupe and dispersion(groupe) < meilleure:
                meilleure = dispersion(groupe)
                resultat = groupe, f"{description} « {mot} »"
        return resultat

    def _chercher(self, nom: str, marque: str) -> list:
        return self._lire(f"{nom}|{normaliser(marque)}", nom, marque,
                          lambda a: type_article(a.titre, a.marque) == nom)

    def _chercher_modele(self, mot: str, marque: str) -> list:
        return self._lire(f"modele:{mot}|{normaliser(marque)}", mot, marque,
                          lambda a: contient_mot(a.titre, mot))

    def _lire(self, cle: str, mots: str, marque: str, garder) -> list:
        """Les annonces de la marque pour ces mots, demandées à Vinted une fois par jour."""
        if cle in self._lus:
            return self._lus[cle]
        connues = self.base.marche(cle, FRAICHEUR_H)
        if connues is not None:
            connues = [a for a in connues if garder(a)]  # lues avec d'anciennes règles, peut-être
            self._lus[cle] = connues
            return connues
        if self.budget <= 0 or self.erreur:
            return []
        self.budget -= 1
        try:
            lues = self.client.rechercher(f"{mots} {marque}", 96)
        except ErreurCollecte as e:
            log.warning("Prix habituel non lu : %s", e)
            self.erreur = e
            return []
        trouvees = [a for a in lues if normaliser(a.marque) == normaliser(marque) and garder(a)]
        self.base.garder_marche(cle, trouvees)
        self._lus[cle] = trouvees
        return trouvees
