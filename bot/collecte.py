"""Collecte en lecture seule des annonces Vinted, sans connexion à un compte.

Le bot ne fait que lire le catalogue public : aucun achat, aucune offre, aucun message.
"""
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from curl_cffi import requests

log = logging.getLogger(__name__)


class ErreurCollecte(Exception):
    """Une requête a échoué, les suivantes peuvent réussir."""


class VintedInjoignable(ErreurCollecte):
    """Inutile d'insister : Vinted ne répond pas du tout, ou nous refuse."""


class VintedBloque(VintedInjoignable):
    """Vinted refuse ce serveur (protection anti-robots ou trop de requêtes)."""


class CollecteCoupee(VintedInjoignable):
    """Tu as coupé la lecture de Vinted : aucune requête ne part."""


@dataclass
class Annonce:
    id: int
    titre: str
    marque: str
    taille: str
    etat: str
    prix: float
    prix_total: float  # prix + protection acheteur, hors port
    devise: str
    url: str
    photo: str
    vendeur: str
    vendeur_id: int = 0


def _montant(valeur) -> float:
    """Vinted renvoie les prix soit en texte, soit en {amount, currency_code}."""
    if isinstance(valeur, dict):
        valeur = valeur.get("amount")
    try:
        return float(str(valeur).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def _devise(item: dict) -> str:
    prix = item.get("price")
    if isinstance(prix, dict):
        return prix.get("currency_code", "EUR")
    return item.get("currency", "EUR")


def _marque_taille_etat(item: dict) -> tuple[str, str, str]:
    """Depuis fin 2026, marque, taille et état sont dans item_box :
    first_line = « Barbour », second_line = « XL · Très bon état »."""
    marque = item.get("brand_title", "")
    taille = item.get("size_title", "")
    etat = item.get("status", "")
    box = item.get("item_box") or {}
    marque = marque or box.get("first_line", "")
    parties = [x.strip() for x in box.get("second_line", "").split("·") if x.strip()]
    if len(parties) >= 2:
        taille, etat = taille or parties[0], etat or parties[-1]
    elif len(parties) == 1 and not (taille or etat):
        etat = parties[0]
    return marque, taille, etat


def convertir(item: dict, domaine: str) -> Annonce:
    prix = _montant(item.get("price"))
    total = _montant(item.get("total_item_price")) or prix + _montant(item.get("service_fee"))
    photo = (item.get("photo") or {}).get("url", "")
    url = item.get("url") or f"/items/{item['id']}"
    if url.startswith("/"):
        url = f"https://{domaine}{url}"
    marque, taille, etat = _marque_taille_etat(item)
    return Annonce(
        id=int(item["id"]),
        titre=item.get("title", ""),
        marque=marque,
        taille=taille,
        etat=etat,
        prix=prix,
        prix_total=total,
        devise=_devise(item),
        url=url,
        photo=photo,
        vendeur=(item.get("user") or {}).get("login", ""),
        vendeur_id=int((item.get("user") or {}).get("id") or 0),
    )


class ClientVinted:
    """Client poli : une session, des pauses entre requêtes, des erreurs claires."""

    def __init__(self, domaine: str = "www.vinted.fr", pause_s: float = 6.0,
                 autorisee=lambda: False):
        self.autorisee = autorisee  # relu avant chaque requête : couper agit tout de suite
        self.domaine = domaine
        self.pause_s = pause_s
        self.session = requests.Session(impersonate="chrome")
        self._derniere = 0.0
        self._initialisee = False
        self._annexes_apres: dict[str, float] = {}  # après un refus, heure du prochain essai

    def _verifier_autorisation(self):
        if not self.autorisee():
            raise CollecteCoupee("La lecture de Vinted est coupée")

    def _attendre(self):
        reste = self.pause_s - (time.monotonic() - self._derniere)
        if reste > 0:
            time.sleep(reste)
        self._derniere = time.monotonic()

    def _demander(self, url: str, **kwargs):
        """Une requête, avec deux nouveaux essais en cas de souci de réseau."""
        for essai in range(3):
            self._attendre()
            self._verifier_autorisation()
            try:
                return self.session.get(url, timeout=20, **kwargs)
            except Exception as e:  # réseau, délai dépassé
                log.warning("Requête échouée (%s), essai %d/3", e, essai + 1)
        raise VintedInjoignable("Vinted injoignable après 3 essais")

    def _refuser_si_bloque(self, r):
        """Un refus ne se règle pas en insistant : on s'arrête et on le dit."""
        if r.headers.get("cf-mitigated") or r.status_code == 429:
            self._initialisee = False
            raise VintedBloque(f"Vinted refuse ce serveur (réponse {r.status_code})")

    def _get(self, url: str, **kwargs):
        for _ in range(2):
            self._initialiser()
            r = self._demander(url, **kwargs)
            self._refuser_si_bloque(r)
            if r.status_code == 200:
                return r
            if r.status_code not in (401, 403):
                log.warning("Réponse inattendue %s sur %s : %s", r.status_code, r.url,
                            r.text[:200].replace("\n", " "))
                raise ErreurCollecte(f"Réponse {r.status_code} de Vinted")
            # Cookie sans doute expiré : une seule nouvelle session.
            log.warning("Vinted répond %s, nouvelle session", r.status_code)
            self._initialisee = False
        raise VintedBloque(f"Vinted refuse ce serveur (réponse {r.status_code})")

    def _initialiser(self):
        """La page d'accueil fournit le cookie de session anonyme exigé par l'API."""
        if self._initialisee:
            return
        self._refuser_si_bloque(self._demander(f"https://{self.domaine}/"))
        self._initialisee = True

    def rechercher(self, texte: str, nombre: int = 48, page: int = 1) -> list[Annonce]:
        # Depuis fin 2026 le catalogue est servi par api.vinted.fr/svc-catalogue
        # (l'ancienne adresse /api/v2/catalog/items renvoie 404).
        api = self.domaine.replace("www.", "api.", 1)
        r = self._get(
            f"https://{api}/svc-catalogue/items",
            params={"search_text": texte, "order": "newest_first", "per_page": nombre,
                    "page": page},
            headers={"Accept": "application/json",
                     "Origin": f"https://{self.domaine}",
                     "Referer": f"https://{self.domaine}/catalog"},
        )
        try:
            items = r.json().get("items", [])
        except ValueError as e:
            raise ErreurCollecte("Réponse Vinted illisible") from e
        # On écarte les annonces sponsorisées, qui ne sont pas des nouveautés.
        items = [i for i in items if i.get("id") and not i.get("promoted")
                 and i.get("content_source") != "search_promoted_items"]
        return [convertir(i, self.domaine) for i in items]

    def _annexe(self, nom: str, url: str, accepte: str):
        """Lecture secondaire (profil, page d'annonce). Un refus ici ne dit rien du catalogue :
        il est signalé comme une simple erreur, et on n'y revient pas avant une heure."""
        if time.monotonic() < self._annexes_apres.get(nom, 0.0):
            raise ErreurCollecte(f"{nom} : refus récent")
        try:
            return self._get(url, headers={"Accept": accepte,
                                           "Referer": f"https://{self.domaine}/"})
        except VintedInjoignable as e:
            self._annexes_apres[nom] = time.monotonic() + 3600
            raise ErreurCollecte(str(e)) from e

    def vendeur(self, vendeur_id: int) -> dict:
        """Profil public d'un vendeur."""
        r = self._annexe("profils", f"https://{self.domaine}/api/v2/users/{vendeur_id}",
                         "application/json")
        try:
            donnees = r.json()
        except ValueError as e:
            raise ErreurCollecte("Profil Vinted illisible") from e
        profil = donnees.get("user", donnees) if isinstance(donnees, dict) else None
        if not isinstance(profil, dict):
            raise ErreurCollecte("Profil Vinted illisible")
        return profil

    def page(self, url: str) -> str:
        """Page publique d'une annonce."""
        return self._annexe("pages", url, "text/html").text

    def image(self, url: str) -> bytes:
        """Une photo, lue sur le serveur d'images de Vinted (pas de pause nécessaire)."""
        self._verifier_autorisation()
        adresse = urlsplit(url)
        if adresse.scheme != "https" or not (adresse.hostname or "").endswith(".vinted.net"):
            raise ErreurCollecte("Adresse de photo inattendue")
        try:
            r = self.session.get(url, timeout=15)
        except Exception as e:  # réseau, délai dépassé
            raise ErreurCollecte(f"Photo injoignable : {e}") from e
        if r.status_code != 200:
            raise ErreurCollecte(f"Photo refusée (réponse {r.status_code})")
        return r.content


def _jetons(taille: str) -> set[str]:
    return {j for j in re.split(r"[\s/|,()]+", taille.lower().replace("w ", "w")) if j}


def filtrer_tailles(annonces: list[Annonce], tailles: list[str]) -> list[Annonce]:
    """Garde les annonces dont la taille correspond exactement à une taille voulue.

    « L » garde « L / 40 / 12 » mais pas « XL ». « W32/L34 » exige W32 et L34.
    Liste vide = toutes les tailles.
    """
    if not tailles:
        return annonces
    voulues = [_jetons(t.replace(",", ".")) for t in tailles]
    return [a for a in annonces
            if any(v <= _jetons(a.taille.replace(",", ".")) for v in voulues)]
