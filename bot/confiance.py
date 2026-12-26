"""Anti-arnaques : additionne des indices simples, sans IA.

Chaque indice vaut 1 à 3 points. À partir de 3, l'annonce est écartée ; en dessous, elle est
montrée avec ce qui doit rendre prudent. Un prix bas n'est jamais un indice : c'est
justement ce que l'on cherche.

Pour ménager Vinted, le profil du vendeur n'est lu que pour les annonces sur le point d'être
montrées. La page de l'annonce, lue au même moment, donne aussi ses autres photos.
"""
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass

from .collecte import ErreurCollecte
from .scoring import Evaluation, normaliser

log = logging.getLogger(__name__)

SEUIL = 3               # points à partir desquels une annonce est écartée
FRAICHEUR_H = 72        # profils et pages sont relus au plus tous les trois jours
AVIS_CONNU = 5          # à partir de là, les indices légers de la page ne comptent plus
AVIS_POUR_NOTER = 3     # une note sur un ou deux avis ne veut rien dire
COPIES = 3              # même article en ligne au moins trois fois
DESCRIPTION_COURTE = 15

Indice = tuple[int, str]  # points, raison affichée

HORS_VINTED = """hors vinted|hors plateforme|hors application|en dehors de vinted|outside vinted|
    outside of vinted|whatsapp|whats app|watsapp|telegram|paypal|western union|virement|mandat cash|
    paysafecard|recharge pcs|coupon pcs|revolut|contactez moi par mail|contacter par mail"""
CONTREFACON = """contrefacon|contrefacons|copie conforme|super copie|qualite miroir|mirror quality|
    dupe|imitation parfaite|counterfeit|replique|repliques|contrefait|contrefaite"""
POUR_PIECES = "pour pieces|pieces detachees|for parts|hors service"
A_REPARER = "a reparer|pour reparation|a restaurer|a recoudre"
EN_LOT = "lot de|lots|en lot|bundle"
FAUX_AVOUE = "non authentique|pas authentique|pas un original|pas un vrai|not authentic"
PHOTOS_D_AILLEURS = """image generee|images generees|photo generee|photos generees|generee par ia|
    generees par ia|ai generated|photo non contractuelle|photos non contractuelles|
    photo d illustration|photos d illustration|photo du site|photos du site|photo internet|
    photos internet|photo prise sur internet|photos prises sur internet|stock photo"""
MAIN_PROPRE = """main propre uniquement|uniquement en main propre|main propre seulement|
    seulement en main propre|que en main propre"""
NEGATIONS = {"pas", "non", "no", "not", "aucun", "aucune", "jamais", "sans", "ni", "ne", "n", "rien"}
REFUS = {"refuse", "refuses", "interdit", "exclu", "evite", "evitez"}
RE_TELEPHONE = re.compile(r"(?<!\d)(?:0|\+33 ?|0033 ?)[67](?:[ .-]?\d{2}){4}(?!\d)")
RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.IGNORECASE)


@dataclass
class Vendeur:
    avis: int
    note: float | None  # étoiles sur 5, None sans avis


@dataclass
class Page:
    """Ce que la page d'une annonce apprend ; None quand on n'a pas su le lire."""
    photos: list[str] | None = None
    description: str | None = None


@dataclass
class Verdict:
    suspecte: bool = False
    reporte: bool = False   # trop de lectures d'un coup : au prochain passage


# --- lecture des réponses de Vinted
def lire_profil(donnees: dict) -> Vendeur | None:
    """La note y va de 0 à 1."""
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


def _donnees_de_page(html: str) -> str:
    """Les données de la page sont réparties dans des self.__next_f.push([1,"…"])."""
    morceaux = []
    for m in re.finditer(r'self\.__next_f\.push\(\[1,\s*(?=")', html):
        try:
            morceaux.append(json.JSONDecoder().raw_decode(html, m.end())[0])
        except ValueError:
            continue
    return "".join(morceaux)


def lire_page(html: str) -> Page:
    page, lecteur = Page(), json.JSONDecoder()
    for brut in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            blocs = json.loads(brut)
        except ValueError:
            continue
        for bloc in blocs if isinstance(blocs, list) else [blocs]:
            if isinstance(bloc, dict) and isinstance(bloc.get("description"), str) \
                    and bloc.get("@type") == "Product":
                page.description = bloc["description"]
    donnees = _donnees_de_page(html)
    for m in re.finditer(r'"photos":\s*(?=\[)', donnees):
        try:
            photos, fin = lecteur.raw_decode(donnees, m.end())
        except ValueError:
            continue
        # Seulement la galerie de l'annonce, pas les articles similaires.
        if '"gallery"' in donnees[max(0, m.start() - 60):m.start()] + donnees[fin:fin + 60]:
            adresses = [p.get("full_size_url") or p.get("url") for p in photos
                        if isinstance(p, dict)]
            page.photos = list(dict.fromkeys(a for a in adresses if a)) or None
            break
    return page


# --- indices
def _mentionne(texte: str, expressions: str, negations: bool = True) -> bool:
    """« paiement hors Vinted » compte, « pas de paiement hors Vinted » non."""
    motifs = "|".join(re.escape(x.strip()) for x in expressions.split("|"))
    for m in re.finditer(rf"\b(?:{motifs})\b", texte):
        avant, apres = texte[:m.start()].split()[-4:], texte[m.end():].split()[:2]
        if not negations or not ((NEGATIONS | REFUS) & set(avant) or REFUS & set(apres)):
            return True
    return False


def a_part(titre: str) -> bool:
    """Un lot, un article à réparer ou une réplique n'a pas le prix d'un article normal : on ne
    le juge pas, et il ne sert pas à juger les autres."""
    propre = normaliser(titre)
    return propre.startswith("lot ") or any(
        _mentionne(propre, x) for x in (EN_LOT, POUR_PIECES, A_REPARER, CONTREFACON))


def indices_texte(texte: str) -> list[Indice]:
    propre, indices = normaliser(texte), []
    if (_mentionne(propre, HORS_VINTED) or RE_TELEPHONE.search(texte) or RE_EMAIL.search(texte)):
        indices.append((3, "demande un contact ou un paiement hors de Vinted"))
    if _mentionne(propre, CONTREFACON) or _mentionne(propre, FAUX_AVOUE, negations=False):
        indices.append((3, "contrefaçon annoncée"))
    if _mentionne(propre, POUR_PIECES):
        indices.append((3, "vendu pour pièces"))
    if _mentionne(propre, A_REPARER):
        indices.append((2, "article à réparer"))
    if _mentionne(propre, PHOTOS_D_AILLEURS):
        indices.append((2, "photos qui ne montrent pas le vrai article"))
    if _mentionne(propre, MAIN_PROPRE):
        indices.append((1, "remise en main propre uniquement"))
    return indices


def indices_vendeur(v: Vendeur) -> list[Indice]:
    if v.avis == 0:
        return [(2, "vendeur sans aucun avis")]
    if v.avis >= AVIS_POUR_NOTER and v.note is not None:
        if v.note < 3:
            return [(3, "vendeur très mal noté")]
        if v.note < 4:
            return [(2, "vendeur mal noté")]
    return []


def indices_page(p: Page) -> list[Indice]:
    indices = indices_texte(p.description or "")
    if p.photos and len(p.photos) == 1:
        indices.append((1, "une seule photo"))
    if p.description is not None and len(p.description.strip()) < DESCRIPTION_COURTE:
        indices.append((1, "description presque vide"))
    return indices


def _points(indices: list[Indice]) -> int:
    return sum(p for p, _ in dict.fromkeys(indices))


class Confiance:
    """Juge les annonces, dans la limite d'un budget de requêtes."""

    def __init__(self, base, client, budget: int = 16):
        self.base, self.client, self.budget = base, client, budget
        self.active = base.lire("anti_arnaques", "1") == "1"
        self.profils_en_panne = self.pages_en_panne = False
        self.copies: Counter = Counter()
        self._vues: set[int] = set()

    def observer(self, annonces: list):
        """Compte les articles qu'un même vendeur a mis plusieurs fois en ligne."""
        for a in annonces:
            if a.vendeur_id and a.id not in self._vues:
                self._vues.add(a.id)
                self.copies[a.vendeur_id, normaliser(a.titre)] += 1

    def _indices(self, annonce, vendeur: Vendeur | None, page: list[Indice]) -> list[Indice]:
        if vendeur and vendeur.avis >= AVIS_CONNU:
            page = [i for i in page if i[0] > 1]
        indices = indices_texte(annonce.titre) + page
        if vendeur:
            indices += indices_vendeur(vendeur)
            if (vendeur.avis < AVIS_CONNU and
                    self.copies[annonce.vendeur_id, normaliser(annonce.titre)] >= COPIES):
                indices.append((2, "même article en ligne plusieurs fois"))
        return list(dict.fromkeys(indices))

    def _vendeur_connu(self, annonce) -> Vendeur | None:
        v = self.base.vendeur(annonce.vendeur_id, FRAICHEUR_H) if annonce.vendeur_id else None
        return Vendeur(*v) if v else None

    def deja_suspecte(self, annonce) -> bool:
        """D'après ce que l'on sait déjà, sans rien demander à Vinted."""
        if not self.active:
            return False
        page = self.base.page(annonce.id, FRAICHEUR_H)
        return self._conclure(annonce, self._indices(
            annonce, self._vendeur_connu(annonce), page[0] if page else []))

    def verifier(self, annonce, ev: Evaluation) -> Verdict:
        """Juge l'annonce et note sur son évaluation ce qu'il faut afficher."""
        page = self.base.page(annonce.id, FRAICHEUR_H)
        vendeur, indices = None, []
        if self.active:
            vendeur = self._vendeur_connu(annonce)
            indices = self._indices(annonce, vendeur, page[0] if page else [])
            if vendeur is None and annonce.vendeur_id and not self.profils_en_panne \
                    and _points(indices) < SEUIL:
                if self.budget <= 0:
                    return Verdict(reporte=True)
                vendeur = self._lire_vendeur(annonce.vendeur_id)
                indices = self._indices(annonce, vendeur, page[0] if page else [])
            if self._conclure(annonce, indices):
                return Verdict(suspecte=True)
        if page is None and not self.pages_en_panne:
            if self.budget <= 0:
                return Verdict(reporte=True)
            page = self._lire_page(annonce)
        ev.photos = page[1] if page else []
        if not self.active:
            return Verdict()

        indices = self._indices(annonce, vendeur, page[0] if page else [])
        if self._conclure(annonce, indices):
            return Verdict(suspecte=True)
        if vendeur is None:
            ev.vendeur = "non vérifié, je n'ai pas pu lire ses étoiles"
        elif vendeur.note is None:
            ev.vendeur = f"{vendeur.avis} avis" if vendeur.avis else "aucun avis"
        else:
            ev.vendeur = f"{vendeur.note:.1f}/5 ({vendeur.avis} avis)".replace(".", ",")
        ev.prudence = [raison for _, raison in indices]
        return Verdict()

    def _conclure(self, annonce, indices: list[Indice]) -> bool:
        if _points(indices) < SEUIL:
            return False
        self.base.noter_ecartee(annonce, [raison for _, raison in indices])
        return True

    def _lire_vendeur(self, vendeur_id: int) -> Vendeur | None:
        self.budget -= 1
        try:
            vendeur = lire_profil(self.client.vendeur(vendeur_id))
        except ErreurCollecte as e:
            log.warning("Vendeur non vérifié : %s", e)
            self.profils_en_panne = True
            return None
        if vendeur:
            self.base.garder_vendeur(vendeur_id, vendeur.avis, vendeur.note)
        return vendeur

    def _lire_page(self, annonce) -> tuple[list[Indice], list[str]] | None:
        self.budget -= 1
        try:
            page = lire_page(self.client.page(annonce.url))
        except ErreurCollecte as e:
            log.warning("Page d'annonce non lue : %s", e)
            self.pages_en_panne = True
            return None
        log.info("Page %s : %s photo(s), description %s", annonce.id, len(page.photos or []),
                 "non lue" if page.description is None else f"de {len(page.description)} lettres")
        indices, photos = indices_page(page), page.photos or []
        self.base.garder_page(annonce.id, indices, photos)
        return indices, photos
