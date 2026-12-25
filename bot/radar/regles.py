"""Règles du radar : filtres, coûts, décision. Fonctions pures, sans base ni réseau.

Tout changement de règle demande une nouvelle VERSION : chaque décision garde la sienne.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from ..confiance import CONTREFACON, FAUX_AVOUE, _mentionne
from . import cote as calcul
from .modeles import (LIBELLES, POSTES_ENTREE, POSTES_SORTIE, PREUVES_DOUTEUSES, RANG_CONFIANCE, UE,
                      Annonce, Confiance, Etat, Montant, Profil, Statut)
from .texte import contient, dimensions_compatibles, lire_dimensions, normaliser, normaliser_taille

VERSION = "1.0.0"
ALERTE, A_VERIFIER, REJET = "ALERTE", "A_VERIFIER", "REJET"

LOTS = "lot|lots|lot de|vendu en lot|bundle"
REPLIQUES = (CONTREFACON + "|" + FAUX_AVOUE
             + "|replique|repliques|fake|imitation|copie|reproduction|contrefait")
PIECES = ("pour pieces|pieces detachees|a reparer|pour reparation|a restaurer|en panne|"
          "for parts|hors service")
ATTRIBUTION_DOUTEUSE = ("dans le gout de|dans le gout d|dans le style|style de|facon de|"
                        "a la maniere de|attribue a|attribuee a|inspire de|inspire par|inspiree de|"
                        "genre de|ecole de|dans l esprit de|dans lesprit de|suiveur de")
# Expressions courantes qui n'ont rien à voir avec une contrefaçon.
SANS_RAPPORT = ("imitation cuir", "imitation fourrure", "imitation daim", "imitation peau",
                "imitation ecaille")

PARAMETRES = {"lots": LOTS, "repliques": REPLIQUES, "pieces": PIECES,
              "attribution_douteuse": ATTRIBUTION_DOUTEUSE, "sans_rapport": SANS_RAPPORT,
              "confiance": calcul.SEUILS_CONFIANCE, "ventes_min": calcul.VENTES_MIN}


@dataclass(frozen=True)
class Motif:
    code: str
    effet: str  # « rejet », « verifier » ou « info »
    texte: str


@dataclass(frozen=True)
class AnnonceNorm:
    """L'annonce d'origine et ses champs normalisés, calculés une seule fois."""
    a: Annonce
    categorie: str
    marque: str
    modele: str
    variante: str
    taille: str
    dims: dict | None
    texte: str  # tout ce qui est lisible, pour les mots requis et exclus

    @classmethod
    def de(cls, a: Annonce) -> "AnnonceNorm":
        return cls(a, normaliser(a.categorie), normaliser(a.marque), normaliser(a.modele),
                   normaliser(a.variante), normaliser_taille(a.taille),
                   lire_dimensions(a.dimensions) if a.dimensions else None,
                   normaliser(" ".join((a.titre, a.marque, a.modele, a.variante))))


@dataclass(frozen=True)
class ProfilNorm:
    id: str
    version: int
    p: Profil
    categories: frozenset
    marques: frozenset
    modeles: frozenset
    variantes: frozenset
    tailles: frozenset
    dims: dict | None

    @classmethod
    def de(cls, id: str, version: int, p: Profil) -> "ProfilNorm":
        def noms(champ):
            valeurs = [getattr(p, champ), *getattr(p, f"alias_{champ}")]
            return frozenset(n for v in valeurs if (n := normaliser(v)))
        return cls(id, version, p, noms("categorie"), noms("marque"), noms("modele"),
                   noms("variante"), frozenset(normaliser_taille(t) for t in p.tailles),
                   lire_dimensions(p.dimensions) if p.dimensions else None)

    def equivalents(self, champ: str, valeur: str) -> frozenset:
        """Les noms validés comme synonymes de cette valeur dans le profil."""
        noms = getattr(self, champ)
        return noms if valeur in noms else frozenset([valeur])


@dataclass
class Ligne:
    """Une ligne du calcul, dans la devise du profil."""
    poste: str
    montant: Decimal | None
    statut: str
    origine: str
    original: str = ""  # montant d'origine quand il a été converti


@dataclass
class Decision:
    profil: ProfilNorm | None
    verdict: str
    motifs: list[Motif]
    couts: list[Ligne] = field(default_factory=list)
    sorties: list[Ligne] = field(default_factory=list)
    cote: "calcul.Cote | None" = None
    cout: Decimal | None = None
    cout_connu: Decimal | None = None
    net: Decimal | None = None
    marge: Decimal | None = None
    rendement_pct: Decimal | None = None
    confiance: Confiance | None = None
    taux: list = field(default_factory=list)

    @property
    def codes(self) -> list[str]:
        return [m.code for m in self.motifs]


def argent(v: Decimal, devise: str = "EUR") -> str:
    """1234.5 -> « 1 234,50 € ». Arrondi d'affichage uniquement."""
    symbole = {"EUR": "€", "GBP": "£", "USD": "$"}.get(devise, devise)
    return f"{v:,.2f}".replace(",", " ").replace(".", ",") + f" {symbole}"


def nombre(v: Decimal, decimales: int = 0) -> str:
    return f"{v:.{decimales}f}".replace(".", ",")


def concerne(n: AnnonceNorm, p: ProfilNorm) -> str | None:
    """None si le profil vise ce genre d'article, sinon la raison."""
    if n.categorie not in p.categories:
        return f"catégorie « {n.a.categorie} », attendu « {p.p.categorie} »"
    if p.marques and n.marque and n.marque not in p.marques:
        return f"marque ou artiste « {n.a.marque} », attendu « {p.p.marque} »"
    return None


def filtrer(n: AnnonceNorm, pn: ProfilNorm, maintenant: datetime) -> list[Motif]:
    a, p, motifs = n.a, pn.p, []

    def rejet(code, texte):
        motifs.append(Motif(code, "rejet", texte))

    def verifier(code, texte):
        motifs.append(Motif(code, "verifier", texte))

    lisible = n.texte
    for expression in SANS_RAPPORT:
        lisible = lisible.replace(expression, " ")
    for code, expressions, nom in (("LOT", LOTS, "un lot"),
                                   ("REPLIQUE", REPLIQUES, "une réplique ou une copie"),
                                   ("POUR_PIECES", PIECES, "un article à réparer ou pour pièces")):
        if _mentionne(lisible, expressions):
            rejet(code, f"Le texte annonce {nom}.")
        elif _mentionne(lisible, expressions, negations=False):
            verifier(f"MENTION_{code}", f"Le texte parle d'{nom}, "
                                        "mais à la forme négative : à lire toi-même.")
    for mot in p.exclusions:
        if (m := normaliser(mot)) and contient(n.texte, m):
            rejet("MOT_EXCLU", f"Contient le mot exclu « {mot} ».")
    for mot in p.mots_requis:
        if (m := normaliser(mot)) and not contient(n.texte, m):
            rejet("MOT_REQUIS_ABSENT", f"Le mot requis « {mot} » n'apparaît pas.")

    if not n.marque:
        verifier("MARQUE_INCONNUE", "La marque ou l'artiste n'est pas indiqué.")
    for champ, valeur, nom, mauvais in (
            ("modeles", n.modele, "modèle ou atelier", "MAUVAIS_MODELE"),
            ("variantes", n.variante, "variante", "MAUVAISE_VARIANTE")):
        voulu, original = getattr(pn, champ), getattr(a, champ[:-1])
        if not valeur:
            verifier(f"{champ[:-1].upper()}_INCONNU" + ("E" if champ == "variantes" else ""),
                     f"{nom.capitalize()} : à préciser pour choisir des ventes comparables.")
        elif voulu and valeur not in voulu:
            rejet(mauvais, f"{nom.capitalize()} « {original} », attendu « {getattr(p, champ[:-1])} ».")

    if pn.tailles:
        if not n.taille:
            verifier("TAILLE_INCONNUE", "La taille n'est pas indiquée.")
        elif n.taille not in pn.tailles:
            rejet("TAILLE_INCOMPATIBLE", f"Taille « {a.taille} », attendu {' ou '.join(p.tailles)}.")
    if pn.dims:
        accord = dimensions_compatibles(n.dims, pn.dims, p.tolerance_dimensions_pct)
        if accord is None:
            verifier("DIMENSIONS_INCONNUES", "Dimensions absentes, sans unité ou incomplètes.")
        elif not accord:
            rejet("TAILLE_INCOMPATIBLE", f"Dimensions « {a.dimensions} », attendu « {p.dimensions} » "
                                         f"à {nombre(p.tolerance_dimensions_pct)} % près.")
    if not n.taille and not n.dims and not pn.tailles and not pn.dims:
        verifier("TAILLE_INCONNUE", "Ni taille ni dimensions : impossible de choisir des ventes comparables.")

    if a.etat == Etat.INCONNU:
        verifier("ETAT_INCONNU", "L'état n'est pas indiqué.")
    elif p.etats and a.etat not in p.etats:
        rejet("ETAT_REFUSE", f"État « {a.etat.replace('_', ' ')} » non accepté par ce profil.")

    if p.pays:
        if not a.pays:
            verifier("PAYS_INCONNU", "Le pays de l'annonce n'est pas indiqué.")
        elif a.pays not in p.pays:
            rejet("HORS_ZONE", f"Pays {a.pays}, attendu {' ou '.join(p.pays)}.")
    elif not a.pays:
        verifier("PAYS_INCONNU", "Pays inconnu : frais de douane impossibles à écarter.")

    if a.preuve_attribution in PREUVES_DOUTEUSES or _mentionne(n.texte, ATTRIBUTION_DOUTEUSE, False):
        verifier("ATTRIBUTION_DOUTEUSE", "« Dans le goût de », « style de » ou « attribué à » ne "
                                         "confirme pas l'auteur.")
    elif p.preuves_acceptees and a.preuve_attribution not in p.preuves_acceptees:
        verifier("ATTRIBUTION_NON_PROUVEE", "Aucune preuve d'attribution acceptée par ce profil.")

    if p.age_max_heures:
        if a.date_publication is None:
            verifier("DATE_INCONNUE", "La date de publication est nécessaire et n'est pas connue.")
        elif not a.date_publication_fiable:
            verifier("DATE_INCERTAINE", "La date de publication n'est pas confirmée.")
        elif maintenant - a.date_publication > timedelta(hours=p.age_max_heures):
            rejet("TROP_ANCIENNE", f"Publiée il y a plus de {p.age_max_heures} h.")
    return motifs


def _ligne(poste: str, m: Montant, devise: str, convertir, base: Decimal | None = None,
           origine: str = "") -> Ligne:
    if m.statut in (Statut.NON_APPLICABLE, Statut.INCLUS):
        texte = "non applicable" if m.statut == Statut.NON_APPLICABLE else "déjà inclus dans le prix"
        return Ligne(poste, Decimal(0), m.statut, m.origine or texte)
    valeur, note = m.montant, m.origine or origine
    if valeur is None and getattr(m, "pourcentage", None) is not None:
        note = f"{nombre(m.pourcentage, 2)} % · {note}".rstrip(" ·")
        valeur = None if base is None else base * m.pourcentage / 100
        converti = valeur
    else:
        converti = None if valeur is None else convertir(valeur, devise)
    if m.nature == "bareme" and m.date_bareme:
        note += f" (barème du {m.date_bareme:%d/%m/%Y})"
    statut = m.statut if converti is not None else Statut.INCONNU
    original = argent(valeur, devise) if converti is not None and converti != valeur else ""
    return Ligne(poste, converti, statut, note, original)


def _hypothese(h: Montant) -> Montant:
    """Un frais d'achat venu du profil n'est jamais « connu » pour cette annonce précise."""
    if h.statut == Statut.CONNU:
        return h.model_copy(update={"statut": Statut.ESTIME})
    return h


def _couts(n: AnnonceNorm, p: Profil, convertir) -> list[Ligne]:
    a = n.a
    lignes = [_ligne("prix", a.prix, a.devise, convertir, origine="annonce")]
    frontiere = bool(a.pays) and a.pays != p.pays_livraison and not {a.pays, p.pays_livraison} <= UE
    for poste in POSTES_ENTREE:
        m = getattr(a, poste)
        if m.statut != Statut.INCONNU:
            lignes.append(_ligne(poste, m, a.devise, convertir, origine="annonce"))
            continue
        h = getattr(p, poste)
        # Une « douane non applicable » pensée pour la France ne vaut pas entre la Suisse et l'UE.
        if poste == "taxes_douane" and h.statut == Statut.NON_APPLICABLE and (frontiere or not a.pays):
            h = Montant()
        lignes.append(_ligne(poste, _hypothese(h), p.devise, convertir, lignes[0].montant,
                             "hypothèse du profil"))
    return lignes


def _total(lignes: list[Ligne]) -> tuple[Decimal | None, Decimal]:
    """Le total s'il est complet, et la somme de ce qui est connu."""
    connu = sum((x.montant for x in lignes if x.montant is not None), Decimal(0))
    return (connu if all(x.montant is not None for x in lignes) else None), connu


def decider(n: AnnonceNorm, pn: ProfilNorm, comparables, taux: "calcul.Change",
            maintenant: datetime) -> Decision:
    """comparables : fonction qui donne les ventes candidates, appelée seulement si nécessaire."""
    p, a = pn.p, n.a
    motifs = filtrer(n, pn, maintenant)
    d = Decision(pn, REJET, motifs)
    change = taux.vers(p.devise, p.taux_age_max_jours, maintenant.date())
    d.taux = change.utilises
    d.couts = _couts(n, p, change)
    d.cout, d.cout_connu = _total(d.couts)
    if p.budget_max is not None and d.cout_connu > p.budget_max:
        motifs.append(Motif("PLAFOND_DEPASSE", "rejet",
                            f"Coût d'au moins {argent(d.cout_connu, p.devise)}, "
                            f"plafond {argent(p.budget_max, p.devise)}."))
    if any(m.effet == "rejet" for m in motifs):
        return d  # un verrou suffit : aucune cote ne peut l'annuler

    if a.prix.statut == Statut.INCONNU:
        motifs.append(Motif("PRIX_INCONNU", "verifier", "Le prix n'est pas indiqué."))
    for x in d.couts[1:]:
        if x.montant is None and change.manque_pas(a.devise):
            motifs.append(Motif("FRAIS_INCONNUS", "verifier",
                                f"{LIBELLES[x.poste]} : montant inconnu."))

    d.cote = calcul.coter(n, pn, comparables(), change, maintenant.date())
    cote = d.cote
    d.sorties = [_ligne(poste, getattr(p, poste), p.devise, change, cote.p25, "hypothèse du profil")
                 for poste in POSTES_SORTIE]
    for poste in POSTES_SORTIE:
        if getattr(p, poste).statut == Statut.INCONNU:
            motifs.append(Motif("FRAIS_INCONNUS", "verifier",
                                f"{LIBELLES[poste]} : à renseigner dans le profil."))
    for devise in change.manquants:
        motifs.append(Motif("TAUX_MANQUANT", "verifier",
                            f"Pas de taux {devise} vers {p.devise} daté de moins de "
                            f"{p.taux_age_max_jours} jours, avec sa source."))

    estime = any(x.statut == Statut.ESTIME for x in d.couts + d.sorties)
    d.confiance = calcul.confiance(cote, estime)
    if estime:
        motifs.append(Motif("FRAIS_ESTIMES", "info", "Des frais sont estimés : confiance baissée d'un niveau."))
    if not cote.exploitable:
        motifs.append(Motif("VENTES_INSUFFISANTES", "verifier",
                            f"{cote.n} vente{'s' if cote.n > 1 else ''} comparable"
                            f"{'s' if cote.n > 1 else ''}, il en faut au moins {calcul.VENTES_MIN}."))
    elif RANG_CONFIANCE[d.confiance] < RANG_CONFIANCE[p.confiance_min]:
        motifs.append(Motif("CONFIANCE_INSUFFISANTE", "verifier",
                            f"Confiance {d.confiance}, il faut au moins {p.confiance_min}."))
    if cote.exploitable and cote.dispersion > calcul.SEUILS_CONFIANCE["haute"][1]:
        motifs.append(Motif("PRIX_DISPERSES", "info",
                            f"Prix de vente dispersés ({nombre(cote.dispersion * 100)} % de la médiane)."))

    sorties, _ = _total(d.sorties)
    if cote.exploitable and sorties is not None:
        d.net = cote.p25 - sorties
    if d.net is not None and d.cout is not None:
        d.marge = d.net - d.cout
        d.rendement_pct = d.marge * 100 / d.cout if d.cout > 0 else None
        if d.cout <= 0:
            motifs.append(Motif("RENDEMENT_INCALCULABLE", "verifier", "Coût nul : rendement non calculable."))

    if any(m.effet == "verifier" for m in motifs):
        d.verdict = A_VERIFIER
        return d
    sous = []
    if d.marge < p.marge_min:
        sous.append(Motif("MARGE_INSUFFISANTE", "rejet",
                          f"Marge prudente {argent(d.marge, p.devise)}, minimum {argent(p.marge_min, p.devise)}."))
    if d.marge * 100 < p.rendement_min_pct * d.cout:  # sans division : la borne est exacte
        sous.append(Motif("RENDEMENT_INSUFFISANT", "rejet",
                          f"Rendement {nombre(d.rendement_pct, 1)} %, minimum "
                          f"{nombre(p.rendement_min_pct, 1)} %."))
    if sous:
        motifs += sous
        return d
    d.verdict = ALERTE
    motifs.insert(0, Motif("BONNE_AFFAIRE", "info",
                           f"Revente prudente {argent(d.net, p.devise)} nets pour un coût complet de "
                           f"{argent(d.cout, p.devise)}."))
    return d

