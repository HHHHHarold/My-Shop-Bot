"""Contrats de données : annonce, comparable, profil, taux de change."""
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field,
                      ValidationError, field_validator, model_validator)

from . import texte

DEVISES = ("EUR", "CHF", "GBP", "PLN", "CZK", "SEK", "DKK", "HUF", "RON", "USD")
UE = frozenset("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
PAYS = UE | frozenset("CH GB NO US LI MC".split())
POSTES_ENTREE = ("port_entrant", "protection", "taxes_douane", "remise_en_etat", "autres_achat")
POSTES_SORTIE = ("commissions", "port_sortant", "autres_sortie")
LIBELLES = {"prix": "Prix", "port_entrant": "Port entrant", "protection": "Protection acheteur",
            "taxes_douane": "Taxes et douane", "remise_en_etat": "Remise en état",
            "autres_achat": "Autres coûts d'achat", "commissions": "Commissions de vente",
            "port_sortant": "Port sortant", "autres_sortie": "Autres coûts de sortie"}


class ErreurValidation(ValueError):
    def __init__(self, motifs: list[str]):
        super().__init__(" ; ".join(motifs))
        self.motifs = motifs


class TypeDonnee(StrEnum):
    MANUEL = "manuel"
    IMPORT = "import"
    SYNTHETIQUE = "synthetique"


class Statut(StrEnum):
    CONNU = "connu"
    ESTIME = "estime"
    INCONNU = "inconnu"
    NON_APPLICABLE = "non_applicable"
    INCLUS = "inclus"  # déjà compris dans le prix : jamais compté deux fois


class Nature(StrEnum):
    AUCUNE = ""
    BAREME = "bareme"
    HYPOTHESE = "hypothese"


class Etat(StrEnum):
    NEUF_ETIQUETTE = "neuf_etiquette"
    NEUF = "neuf"
    TRES_BON = "tres_bon"
    BON = "bon"
    SATISFAISANT = "satisfaisant"
    INCONNU = "inconnu"


class Preuve(StrEnum):
    SIGNATURE = "signature"
    CACHET = "cachet_atelier"
    CERTIFICAT = "certificat"
    FACTURE = "facture"
    ETIQUETTE = "etiquette"
    ATTRIBUE_A = "attribue_a"
    GOUT_DE = "dans_le_gout_de"
    AUCUNE = "aucune"
    INCONNUE = "inconnue"


PREUVES_CONFIRMEES = {Preuve.SIGNATURE, Preuve.CACHET, Preuve.CERTIFICAT, Preuve.FACTURE,
                      Preuve.ETIQUETTE}
PREUVES_DOUTEUSES = {Preuve.ATTRIBUE_A, Preuve.GOUT_DE}


class StatutVente(StrEnum):
    VENDU = "VENDU"
    AFFICHE = "AFFICHE"
    INVENDU = "INVENDU"


class BasePrix(StrEnum):
    CONVENU = "convenu"
    MARTEAU = "marteau"
    FRAIS_INCLUS = "frais_inclus"
    INCONNUE = "inconnue"


class Confiance(StrEnum):
    HAUTE = "haute"
    MOYENNE = "moyenne"
    FAIBLE = "faible"


RANG_CONFIANCE = {Confiance.FAIBLE: 0, Confiance.MOYENNE: 1, Confiance.HAUTE: 2}

_SYNONYMES = {
    Etat: {"": "inconnu", "inconnue": "inconnu", "neuf avec etiquette": "neuf_etiquette",
           "neuf avec etiquettes": "neuf_etiquette", "neuf sans etiquette": "neuf",
           "neuf sans etiquettes": "neuf", "tres bon etat": "tres_bon", "bon etat": "bon",
           "etat satisfaisant": "satisfaisant"},
    Preuve: {"": "inconnue", "inconnu": "inconnue", "signe": "signature", "cachet": "cachet_atelier",
             "attribue": "attribue_a", "attribue a": "attribue_a",
             "dans le gout de": "dans_le_gout_de"},
    BasePrix: {"": "inconnue", "prix convenu": "convenu", "frais compris": "frais_inclus"},
    StatutVente: {"vendu": "VENDU", "affiche": "AFFICHE", "invendu": "INVENDU"},
    Statut: {"": "inconnu", "na": "non_applicable", "n a": "non_applicable",
             "deja inclus": "inclus"},
    Nature: {"hypotheses": "hypothese"}, TypeDonnee: {}, Confiance: {},
}


def _choix(enumeration):
    def lire(v: Any):
        if isinstance(v, enumeration):
            return v
        if v is not None and not isinstance(v, str):
            raise ValueError("texte attendu")
        cle = texte.normaliser(v or "")
        valeur = _SYNONYMES[enumeration].get(cle, cle.replace(" ", "_"))
        for e in enumeration:
            if e.value.lower() == valeur.lower():
                return e
        attendu = ", ".join(e.value for e in enumeration if e.value)
        raise ValueError(f"valeur « {(v or '')[:40]} » inconnue (attendu : {attendu})")
    return BeforeValidator(lire)


def lire_decimal(v: Any, decimales: int = 2) -> Decimal | None:
    """Accepte « 49,90 » ou « 49.90 ». Refuse NaN, exposants, séparateurs de milliers et négatifs."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool) or not isinstance(v, (str, int, float, Decimal)):
        raise ValueError("nombre attendu")
    brut = format(v, "f") if isinstance(v, Decimal) else str(v).strip()
    if not re.fullmatch(rf"[0-9]{{1,7}}([.,][0-9]{{1,{decimales}}})?", brut):
        raise ValueError(f"montant « {brut[:30]} » invalide (exemple attendu : 49,90)")
    return Decimal(brut.replace(",", "."))


def _pays(v: str) -> str:
    v = v.strip().upper()
    if v and v not in PAYS:
        raise ValueError(f"pays « {v[:10]} » inconnu (code à deux lettres, par exemple FR ou CH)")
    return v


def _devise(v: str) -> str:
    v = v.strip().upper()
    if v not in DEVISES:
        raise ValueError(f"devise « {v[:10]} » invalide (attendu : {', '.join(DEVISES)})")
    return v


def _liste(v: Any) -> Any:
    """Un champ de formulaire contient un élément par ligne."""
    if isinstance(v, str):
        v = v.splitlines()
    if isinstance(v, (list, tuple)):
        return [x for x in v if not isinstance(x, str) or x.strip()]
    return [] if v is None else v


Texte = Annotated[str, BeforeValidator(lambda v: "" if v is None else str(v) if isinstance(v, (int, Decimal)) else v),
                  AfterValidator(texte.nettoyer), Field(max_length=120)]
TexteLong = Annotated[str, BeforeValidator(lambda v: "" if v is None else v),
                      AfterValidator(texte.nettoyer), Field(max_length=300)]
Pays = Annotated[Texte, AfterValidator(_pays)]
Devise = Annotated[Texte, AfterValidator(_devise)]
Nombre = Annotated[Decimal | None, BeforeValidator(lire_decimal)]
Pourcent = Annotated[Annotated[Decimal, Field(le=1000)] | None,
                     BeforeValidator(lambda v: lire_decimal(v, 4))]
Liste = Annotated[list[Texte], BeforeValidator(_liste), Field(max_length=50)]
ChoixEtat = Annotated[Etat, _choix(Etat)]
ChoixPreuve = Annotated[Preuve, _choix(Preuve)]


class Modele(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=False)


def aujourd_hui() -> date:
    return datetime.now(timezone.utc).date()


class Montant(Modele):
    """Un montant et ce qu'on en sait. Zéro connu n'est pas un montant inconnu."""
    montant: Nombre = None
    statut: Annotated[Statut, _choix(Statut)] = Statut.INCONNU
    origine: TexteLong = ""
    nature: Annotated[Nature, _choix(Nature)] = Nature.AUCUNE
    date_bareme: date | None = None

    def _valeur_presente(self) -> bool:
        return self.montant is not None

    @model_validator(mode="after")
    def _coherent(self):
        present = self._valeur_presente()
        if self.statut in (Statut.CONNU, Statut.ESTIME) and not present:
            raise ValueError(f"montant absent alors que le statut est « {self.statut} »")
        if self.statut in (Statut.INCONNU, Statut.NON_APPLICABLE, Statut.INCLUS) and present:
            raise ValueError(f"montant présent alors que le statut est « {self.statut} »")
        if self.statut == Statut.ESTIME:
            if self.nature == Nature.AUCUNE or not self.origine:
                raise ValueError("un montant estimé doit indiquer sa nature (bareme ou hypothese) "
                                 "et son origine")
            if self.nature == Nature.BAREME and self.date_bareme is None:
                raise ValueError("un barème doit être daté")
        if self.date_bareme and self.date_bareme > aujourd_hui():
            raise ValueError("date de barème dans le futur")
        return self


class Hypothese(Montant):
    """Frais par défaut d'un profil : montant fixe ou pourcentage, jamais les deux."""
    pourcentage: Pourcent = None

    def _valeur_presente(self) -> bool:
        if self.montant is not None and self.pourcentage is not None:
            raise ValueError("choisir un montant ou un pourcentage, pas les deux")
        return self.montant is not None or self.pourcentage is not None


class Produit(Modele):
    categorie: Texte
    marque: Texte = ""  # ou artiste
    modele: Texte = ""  # ou atelier
    variante: Texte = ""  # couleur, matière, ou type de pièce
    taille: Texte = ""
    dimensions: Texte = ""
    etat: ChoixEtat = Etat.INCONNU
    preuve_attribution: ChoixPreuve = Preuve.INCONNUE

    @field_validator("categorie")
    @classmethod
    def _categorie(cls, v):
        if not texte.normaliser(v):
            raise ValueError("catégorie obligatoire")
        return v


def _url(v: str) -> str:
    if v:
        texte.url_canonique(v)
    return v


Url = Annotated[str, BeforeValidator(lambda v: "" if v is None else v.strip() if isinstance(v, str) else v),
                Field(max_length=2048), AfterValidator(_url)]


class Annonce(Produit):
    source: Texte
    type: Annotated[TypeDonnee, _choix(TypeDonnee)]
    id_source: Texte = ""
    url: Url = ""
    titre: TexteLong
    pays: Pays = ""
    devise: Devise
    prix: Montant = Montant()
    port_entrant: Montant = Montant()
    protection: Montant = Montant()
    taxes_douane: Montant = Montant()
    remise_en_etat: Montant = Montant()
    autres_achat: Montant = Montant()
    date_publication: datetime | None = None
    date_publication_fiable: bool = False

    @field_validator("titre")
    @classmethod
    def _titre(cls, v):
        if not v:
            raise ValueError("titre obligatoire")
        return v

    @field_validator("source")
    @classmethod
    def _source(cls, v):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", v):
            raise ValueError("source attendue en minuscules, sans espace (exemple : vinted)")
        return v

    @model_validator(mode="after")
    def _verifier(self):
        if not self.id_source and not self.url:
            raise ValueError("il faut un identifiant source ou un lien")
        if self.prix.statut in (Statut.INCLUS, Statut.NON_APPLICABLE):
            raise ValueError("le prix doit être connu, estimé ou inconnu")
        if d := self.date_publication:
            if d.tzinfo is None:
                raise ValueError("date de publication sans fuseau horaire (exemple : 2026-12-24T18:30:00+01:00)")
            if d > datetime.now(timezone.utc) + timedelta(seconds=60):
                raise ValueError("date de publication dans le futur")
        return self


class Comparable(Produit):
    id: Texte
    type: Annotated[TypeDonnee, _choix(TypeDonnee)]
    reference: TexteLong = ""
    url: Url = ""
    date: date
    statut: Annotated[StatutVente, _choix(StatutVente)]
    marche: Pays
    devise: Devise
    prix: Nombre
    base: Annotated[BasePrix, _choix(BasePrix)] = BasePrix.INCONNUE
    provenance: TexteLong
    frais_acheteur_pct: Pourcent = None
    frais_acheteur_montant: Nombre = None
    methode_frais: TexteLong = ""

    @model_validator(mode="after")
    def _verifier(self):
        if not self.id:
            raise ValueError("id obligatoire")
        if not self.reference and not self.url:
            raise ValueError("référence ou lien obligatoire pour distinguer les ventes")
        if not self.provenance:
            raise ValueError("provenance obligatoire")
        if not self.marche:
            raise ValueError("marché obligatoire (FR, CH…)")
        if self.prix is None or self.prix <= 0:
            raise ValueError("prix strictement positif obligatoire")
        if self.date > aujourd_hui():
            raise ValueError("date dans le futur")
        if self.frais_acheteur_pct is not None and self.frais_acheteur_montant is not None:
            raise ValueError("frais acheteur en pourcentage ou en montant, pas les deux")
        if (self.frais_acheteur_pct is not None or self.frais_acheteur_montant is not None) \
                and not self.methode_frais:
            raise ValueError("méthode obligatoire quand des frais acheteur sont indiqués")
        return self


class Taux(Modele):
    de: Devise
    vers: Devise
    taux: Annotated[Decimal, BeforeValidator(lambda v: lire_decimal(v, 8)), Field(gt=0)]
    date: date
    source: TexteLong

    @model_validator(mode="after")
    def _verifier(self):
        if self.de == self.vers:
            raise ValueError("les deux devises sont identiques")
        if not self.source:
            raise ValueError("source du taux obligatoire")
        if self.date > aujourd_hui():
            raise ValueError("date dans le futur")
        return self


class Profil(Modele):
    nom: Texte
    description: TexteLong = ""
    categorie: Texte
    alias_categorie: Liste = []
    marque: Texte = ""
    alias_marque: Liste = []
    modele: Texte = ""
    alias_modele: Liste = []
    variante: Texte = ""
    alias_variante: Liste = []
    tailles: Liste = []
    dimensions: Texte = ""
    tolerance_dimensions_pct: Annotated[Decimal, BeforeValidator(lire_decimal), Field(le=50)] = Decimal(10)
    etats: Annotated[list[ChoixEtat], BeforeValidator(_liste)] = []
    preuves_acceptees: Annotated[list[ChoixPreuve], BeforeValidator(_liste)] = []
    pays: Annotated[list[Pays], BeforeValidator(_liste)] = []
    pays_livraison: Pays = "FR"
    marche_revente: Pays = "FR"
    devise: Devise = "EUR"
    budget_max: Nombre = None
    mots_requis: Liste = []
    exclusions: Liste = []
    marge_min: Annotated[Decimal, BeforeValidator(lire_decimal)] = Decimal(25)
    rendement_min_pct: Annotated[Decimal, BeforeValidator(lire_decimal)] = Decimal(25)
    age_max_heures: Annotated[Annotated[int, Field(ge=1, le=87600)] | None,
                              BeforeValidator(lambda v: None if v == "" else v)] = None
    fenetre_jours: Annotated[int, Field(ge=1, le=3650)] = 180
    base_cote: Annotated[BasePrix, _choix(BasePrix)] = BasePrix.CONVENU
    confiance_min: Annotated[Confiance, _choix(Confiance)] = Confiance.MOYENNE
    taux_age_max_jours: Annotated[int, Field(ge=0, le=365)] = 7
    port_entrant: Hypothese = Hypothese()
    protection: Hypothese = Hypothese()
    taxes_douane: Hypothese = Hypothese()
    remise_en_etat: Hypothese = Hypothese()
    autres_achat: Hypothese = Hypothese()
    commissions: Hypothese = Hypothese()
    port_sortant: Hypothese = Hypothese()
    autres_sortie: Hypothese = Hypothese()

    @model_validator(mode="after")
    def _verifier(self):
        if not texte.normaliser(self.nom) or not texte.normaliser(self.categorie):
            raise ValueError("nom et catégorie obligatoires")
        for champ in ("categorie", "marque", "modele", "variante"):
            if getattr(self, f"alias_{champ}") and not getattr(self, champ):
                raise ValueError(f"alias de {champ} sans {champ} de référence")
        if self.dimensions and texte.lire_dimensions(self.dimensions) is None:
            raise ValueError("dimensions illisibles (exemple : H 25 x D 12 cm)")
        if not self.pays_livraison or not self.marche_revente:
            raise ValueError("pays de livraison et marché de revente obligatoires")
        if self.base_cote == BasePrix.INCONNUE:
            raise ValueError("la base de la cote doit être connue")
        if self.confiance_min == Confiance.FAIBLE:
            raise ValueError("la confiance minimale est au moins « moyenne »")
        if PREUVES_CONFIRMEES.isdisjoint(self.preuves_acceptees) and self.preuves_acceptees \
                or not PREUVES_CONFIRMEES.issuperset(self.preuves_acceptees):
            raise ValueError("une preuve acceptée doit être une vraie preuve (signature, cachet…)")
        for p in POSTES_ENTREE + POSTES_SORTIE:
            if getattr(self, p).statut == Statut.INCLUS and p in POSTES_ENTREE:
                raise ValueError("« inclus dans le prix » se déclare sur l'annonce, pas sur le profil")
        return self


_MESSAGES = {"missing": "champ obligatoire absent", "string_too_long": "texte trop long",
             "string_type": "texte attendu", "extra_forbidden": "champ inconnu",
             "too_long": "trop long", "date_from_datetime_parsing": "date invalide (AAAA-MM-JJ)",
             "date_parsing": "date invalide (AAAA-MM-JJ)", "datetime_parsing": "date et heure invalides",
             "datetime_from_date_parsing": "date et heure invalides",
             "int_parsing": "nombre entier attendu", "less_than_equal": "valeur trop grande",
             "greater_than_equal": "valeur trop petite", "greater_than": "valeur trop petite",
             "decimal_type": "nombre obligatoire"}


def valider(classe, donnees: dict):
    """Construit le modèle ou lève ErreurValidation avec des motifs lisibles."""
    try:
        return classe.model_validate(donnees)
    except ValidationError as e:
        motifs = []
        for err in e.errors(include_url=False, include_input=False):
            champ = ".".join(str(x) for x in err["loc"])
            if err["type"] == "value_error":
                message = str(err["ctx"]["error"])
            else:
                message = _MESSAGES.get(err["type"], "valeur invalide")
            motifs.append(f"{champ} : {message}" if champ else message)
        raise ErreurValidation(motifs) from None
