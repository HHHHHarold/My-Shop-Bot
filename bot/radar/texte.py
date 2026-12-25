"""Normalisation : textes, dimensions, liens. L'original est toujours conservé à côté."""
import re
import unicodedata
from decimal import Decimal
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit

from ..scoring import normaliser as _normaliser

_BIDI = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")

# La même normalisation que les recherches du bot, gardée en mémoire.
normaliser = lru_cache(maxsize=20_000)(_normaliser)


def nettoyer(texte: str) -> str:
    """Garde le texte tel quel, mais refuse les caractères invisibles dangereux."""
    texte = re.sub(r"[\t\r\n]+", " ", texte).strip()
    for c in texte:
        if unicodedata.category(c) in ("Cc", "Cs") or c in _BIDI:
            raise ValueError("caractère de contrôle ou encodage invalide")
    return texte


def contient(texte_normalise: str, expression_normalisee: str) -> bool:
    """Mots entiers seulement : « lot » n'est pas dans « pilote »."""
    return f" {expression_normalisee} " in f" {texte_normalise} "


_TAILLES = {"extra small": "xs", "small": "s", "medium": "m", "large": "l", "extra large": "xl",
            "taille unique": "unique", "one size": "unique", "tu": "unique"}


def normaliser_taille(texte: str) -> str:
    """« Taille L » et « Large » -> « l ». Aucune conversion entre pays (FR 40, IT 44)."""
    t = normaliser(texte)
    t = _TAILLES.get(t, t)
    t = re.sub(r"^(taille|size|t) (?=\S)", "", t)
    return _TAILLES.get(t, t)


_AXES = {"h": "h", "haut": "h", "hauteur": "h", "l": "l", "larg": "l", "largeur": "l", "p": "p",
         "prof": "p", "profondeur": "p", "d": "d", "diam": "d", "diametre": "d", "long": "long",
         "longueur": "long"}
_UNITES = {"mm": Decimal(1), "cm": Decimal(10), "m": Decimal(1000), "in": Decimal("25.4"),
           "pouce": Decimal("25.4"), "pouces": Decimal("25.4"), '"': Decimal("25.4")}
_MESURE = re.compile(r'([a-z]+)?\.?\s*[:=]?\s*(\d{1,5}(?:[.,]\d{1,3})?)\s*(mm|cm|m\b|in\b|pouces?|")?')


def lire_dimensions(texte: str) -> dict[str, Decimal] | None:
    """« H 25 x D 12 cm » -> {'h': 250, 'd': 120} en mm. None si c'est ambigu ou sans unité."""
    t = unicodedata.normalize("NFD", texte.casefold().replace("ø", "d "))
    t = "".join(c for c in t if not unicodedata.combining(c)).replace("×", "x")
    t = re.sub(r"(?<=[\d\sm\"n])x(?=[\s\da-z])", " ; ", t)
    morceaux = [m.strip() for m in re.split(r"[;/]", t) if m.strip()]
    if not morceaux:
        return None
    trouves, unite = [], None
    for morceau in reversed(morceaux):  # « 25 x 12 cm » : l'unité de droite vaut pour la gauche
        m = _MESURE.fullmatch(morceau)
        if not m:
            return None
        nom, valeur, u = m.groups()
        unite = u or unite
        if unite is None or (nom and nom not in _AXES):
            return None
        trouves.append((_AXES.get(nom), Decimal(valeur.replace(",", ".")) * _UNITES[unite]))
    trouves.reverse()
    noms = [n for n, _ in trouves]
    if any(noms) and (not all(noms) or len(set(noms)) != len(noms)):
        return None
    if any(v <= 0 for _, v in trouves):
        return None
    return {n or f"c{i}": v for i, (n, v) in enumerate(trouves, 1)}


def dimensions_compatibles(a: dict | None, b: dict | None, tolerance_pct: Decimal) -> bool | None:
    """None quand la comparaison est impossible (mesure absente ou axes différents)."""
    if not a or not b or a.keys() != b.keys():
        return None
    return all(abs(a[k] - b[k]) * 100 <= tolerance_pct * b[k] for k in b)


_SUIVI = re.compile(r"^(utm_.*|fbclid|gclid|mc_.*|_ga|ref|referrer|source|campaign|share.*|"
                    r"homepage_session_id|search_id|time|locale)$", re.I)


def url_canonique(url: str) -> str:
    """Lien sans suivi. Lève ValueError si le lien n'est pas en HTTPS ou est malformé."""
    if any(c.isspace() for c in url) or "\\" in url:
        raise ValueError("lien malformé")
    try:
        p = urlsplit(url)
        hote, port = (p.hostname or "").rstrip("."), p.port
    except ValueError:
        raise ValueError("lien malformé") from None
    if p.scheme.lower() != "https":
        raise ValueError("lien refusé : seuls les liens https sont acceptés")
    if p.username is not None or p.password is not None or port not in (None, 443):
        raise ValueError("lien refusé : identifiant ou port inhabituel dans l'adresse")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", hote):
        raise ValueError("lien malformé")
    if hote.startswith("www."):
        hote = hote[4:]
    chemin = p.path.rstrip("/") or "/"
    if hote.startswith("vinted."):
        if m := re.match(r"^/items/(\d+)", chemin):  # le titre dans le lien peut changer
            return f"https://{hote}/items/{m[1]}"
    parametres = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                        if not _SUIVI.match(k))
    return f"https://{hote}{chemin}" + (f"?{urlencode(parametres)}" if parametres else "")


def domaine_approuve(url: str, domaines: frozenset) -> bool:
    try:
        return urlsplit(url_canonique(url)).hostname in domaines
    except ValueError:
        return False


def id_vinted(url: str) -> str | None:
    """Numéro lu dans le lien collé, sans visiter la page."""
    m = re.match(r"^https://vinted\.[a-z.]+/items/(\d+)$", url_canonique(url))
    return m[1] if m else None
