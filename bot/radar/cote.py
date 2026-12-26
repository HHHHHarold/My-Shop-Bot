"""Cote : ce que l'article s'est vraiment vendu, d'après des ventes comparables."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .modeles import (PREUVES_CONFIRMEES, PREUVES_DOUTEUSES, RANG_CONFIANCE, BasePrix, Comparable,
                      Confiance, Etat, Preuve, StatutVente, Taux, TypeDonnee)
from .texte import dimensions_compatibles, lire_dimensions, normaliser, normaliser_taille

VENTES_MIN = 4
SEUILS_CONFIANCE = {"haute": (8, Decimal("0.35")), "moyenne": (VENTES_MIN, Decimal("0.60"))}

EXCLUSIONS = {
    "AFFICHE": "prix affiché, pas une vente", "INVENDU": "invendu",
    "DONNEE_FICTIVE": "vente fictive, ignorée pour une vraie annonce",
    "DONNEE_REELLE": "vente réelle, ignorée pour une annonce fictive",
    "MARCHE_DIFFERENT": "autre marché", "HORS_PERIODE": "hors période",
    "VARIANTE_DIFFERENTE": "autre variante ou variante inconnue",
    "ETAT_DIFFERENT": "autre état ou état inconnu",
    "TAILLE_DIFFERENTE": "autre taille ou taille inconnue",
    "ATTRIBUTION_DIFFERENTE": "attribution différente",
    "BASE_INCOMPATIBLE": "base de prix différente ou inconnue",
    "TAUX_MANQUANT": "pas de taux de change valable", "DOUBLON": "même vente déjà comptée"}


@dataclass(frozen=True)
class ComparableNorm:
    c: Comparable
    cle: str  # référence ou lien sans suivi : distingue deux ventes
    variante: str
    taille: str
    dims: dict | None

    @classmethod
    def de(cls, c: Comparable, cle: str) -> "ComparableNorm":
        return cls(c, cle, normaliser(c.variante), normaliser_taille(c.taille),
                   lire_dimensions(c.dimensions) if c.dimensions else None)


@dataclass
class Retenu:
    c: Comparable
    prix: Decimal  # dans la devise du profil et sur la base demandée


@dataclass
class Cote:
    base: str
    devise: str
    debut: date
    fin: date
    retenus: list[Retenu] = field(default_factory=list)
    exclus: list[tuple[str, str]] = field(default_factory=list)  # (id, code)
    mediane: Decimal | None = None
    p25: Decimal | None = None
    p75: Decimal | None = None
    affiches: list[Decimal] = field(default_factory=list)  # repère de concurrence seulement

    @property
    def n(self) -> int:
        return len(self.retenus)

    @property
    def exploitable(self) -> bool:
        return self.n >= VENTES_MIN and bool(self.mediane)

    @property
    def dispersion(self) -> Decimal | None:
        return (self.p75 - self.p25) / self.mediane if self.mediane else None


class Change:
    """Taux fournis par l'utilisateur, datés et sourcés. Aucun taux n'est deviné ni téléchargé."""

    def __init__(self, taux: list[Taux]):
        self.taux = taux

    def vers(self, devise: str, age_max: int, jour: date) -> "Conversion":
        return Conversion(self.taux, devise, age_max, jour)


class Conversion:
    def __init__(self, taux: list[Taux], devise: str, age_max: int, jour: date):
        self.devise, self.utilises, self.manquants = devise, [], []
        self._valables = {}
        for t in sorted(taux, key=lambda t: t.date):
            if t.vers == devise and t.date <= jour and (jour - t.date).days <= age_max:
                self._valables[t.de] = t

    def __call__(self, montant: Decimal, devise: str, obligatoire: bool = True) -> Decimal | None:
        if devise == self.devise:
            return montant
        t = self._valables.get(devise)
        if t is None:
            if obligatoire and devise not in self.manquants:
                self.manquants.append(devise)
            return None
        if t not in self.utilises:
            self.utilises.append(t)
        return montant * t.taux

    def manque_pas(self, devise: str) -> bool:
        return devise == self.devise or devise in self._valables


def quantile(tries: list[Decimal], q: Decimal) -> Decimal:
    """Quantile linéaire (méthode « inclusive », la même que celle d'un tableur)."""
    position = (len(tries) - 1) * q
    bas = int(position)
    haut = min(bas + 1, len(tries) - 1)
    return tries[bas] + (tries[haut] - tries[bas]) * (position - bas)


def _attribution(preuve: Preuve) -> str:
    if preuve in PREUVES_CONFIRMEES:
        return "confirmee"
    return "douteuse" if preuve in PREUVES_DOUTEUSES else "non_confirmee"


def _sur_base(c: Comparable, voulue: BasePrix) -> Decimal | None:
    """Le prix sur la base voulue, converti seulement si les frais et la méthode sont connus."""
    if c.base == voulue:
        return c.prix
    if {c.base, voulue} != {BasePrix.MARTEAU, BasePrix.FRAIS_INCLUS} or not c.methode_frais:
        return None
    ajouter = voulue == BasePrix.FRAIS_INCLUS
    if c.frais_acheteur_montant is not None:
        prix = c.prix + (c.frais_acheteur_montant if ajouter else -c.frais_acheteur_montant)
        return prix if prix > 0 else None
    if c.frais_acheteur_pct is not None:
        facteur = 1 + c.frais_acheteur_pct / 100
        return c.prix * facteur if ajouter else c.prix / facteur
    return None


def _exclusion(n, pn, x: ComparableNorm, debut: date, fin: date) -> str | None:
    """Pourquoi cette ligne n'est pas une vente comparable. None si elle l'est."""
    c, p = x.c, pn.p
    if (c.type == TypeDonnee.SYNTHETIQUE) != (n.a.type == TypeDonnee.SYNTHETIQUE):
        return "DONNEE_FICTIVE" if c.type == TypeDonnee.SYNTHETIQUE else "DONNEE_REELLE"
    if c.marche != p.marche_revente:
        return "MARCHE_DIFFERENT"
    if not n.variante or x.variante not in pn.equivalents("variantes", n.variante):
        return "VARIANTE_DIFFERENTE"
    if c.etat != n.a.etat or c.etat == Etat.INCONNU:
        return "ETAT_DIFFERENT"
    if n.taille:
        if x.taille != n.taille:
            return "TAILLE_DIFFERENTE"
    elif not dimensions_compatibles(x.dims, n.dims, p.tolerance_dimensions_pct):
        return "TAILLE_DIFFERENTE"
    if _attribution(c.preuve_attribution) != _attribution(n.a.preuve_attribution) and (
            p.preuves_acceptees or "douteuse" in (_attribution(c.preuve_attribution),
                                                  _attribution(n.a.preuve_attribution))):
        return "ATTRIBUTION_DIFFERENTE"
    if not debut <= c.date <= fin:
        return "HORS_PERIODE"
    return None


def coter(n, pn, comparables: list[ComparableNorm], change: Conversion, jour: date) -> Cote:
    p = pn.p
    cote = Cote(p.base_cote, p.devise, jour - timedelta(days=p.fenetre_jours), jour)
    vues: set[str] = set()
    # Ordre fixe : à données égales, le même exemplaire d'un doublon est toujours gardé.
    for x in sorted(comparables, key=lambda x: (-x.c.date.toordinal(), x.c.id)):
        c, code = x.c, _exclusion(n, pn, x, cote.debut, cote.fin)
        if code is None and c.statut != StatutVente.VENDU:
            code = c.statut.value
            if code == "AFFICHE" and (prix := change(c.prix, c.devise, obligatoire=False)) is not None:
                cote.affiches.append(prix)
        if code is None and x.cle in vues:
            code = "DOUBLON"
        if code is None:
            sur_base = _sur_base(c, p.base_cote)
            prix = None if sur_base is None else change(sur_base, c.devise, obligatoire=False)
            if sur_base is None:
                code = "BASE_INCOMPATIBLE"
            elif prix is None:
                code = "TAUX_MANQUANT"
            else:
                vues.add(x.cle)
                cote.retenus.append(Retenu(c, prix))
        if code is not None:
            cote.exclus.append((c.id, code))
    if cote.retenus:
        prix = sorted(r.prix for r in cote.retenus)
        cote.p25, cote.mediane, cote.p75 = (quantile(prix, Decimal(q)) for q in ("0.25", "0.5", "0.75"))
    return cote


def confiance(cote: Cote, frais_estimes: bool) -> Confiance:
    """Règle fixe, pas une probabilité. « Haute » est testée en premier."""
    niveau = Confiance.FAIBLE
    if cote.mediane:
        for nom in (Confiance.HAUTE, Confiance.MOYENNE):
            ventes, ecart = SEUILS_CONFIANCE[nom]
            if cote.n >= ventes and cote.p75 - cote.p25 <= ecart * cote.mediane:
                niveau = nom
                break
    if frais_estimes and niveau != Confiance.FAIBLE:
        niveau = next(c for c, r in RANG_CONFIANCE.items() if r == RANG_CONFIANCE[niveau] - 1)
    return niveau
