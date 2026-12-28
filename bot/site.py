"""Relie le bot au site « Ma Veille » : mêmes règles que sur Telegram, pour chaque utilisateur.

Le site garde les comptes, les recherches et les choix de chacun. Le bot vient y lire quoi
chercher, puis y dépose les offres et les réponses. Sans SITE_URL ni CLE_BOT, rien ne change.
"""
import html
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timezone

import requests

from .bilan import (_raison, _suspectes, affaires, autre_taille, autres, compte_affaires,
                    premier_bilan, suite, toutes)
from .collecte import VintedInjoignable
from .config import Recherche
from .confiance import FRAICHEUR_H
from .conversation import resume
from .main import Bilan, traiter
from .marche import BUDGET, type_article
from .requete import comprendre
from .scoring import normaliser

log = logging.getLogger(__name__)

SONDAGE_S = 15     # le site a-t-il une demande ? lecture très légère
PAGES = 3          # une demande remonte plus loin que les nouveautés
PAR_PAGE = 96      # autant de requêtes, deux fois plus d'annonces lues
PAR_RECHERCHE = 8  # au-delà, vérifier les vendeurs prendrait plus de deux minutes
PAR_ENVOI = 2      # une recherche lancée sur le site montre ses résultats au fur et à mesure
AFFAIRES_MAX = 16  # nouvelles bonnes affaires vérifiées pour une demande
ASSEZ_D_AFFAIRES = 4  # en dessous, on montre aussi d'autres annonces
BUDGET_PRIX = 10   # requêtes de prix habituels quand quelqu'un attend le résultat
RATTRAPAGE_S = 1800  # après une coupure plus longue, la surveillance remonte plus loin
REESSAI_S = 600    # une réponse que le site n'a pas reçue n'est pas recalculée tout de suite
LOT = 100          # maximum accepté par le site en un envoi


def en_clair(texte: str) -> str:
    """Un message écrit pour Telegram, sans mise en forme ni numéro de recherche."""
    texte = html.unescape(re.sub(r"<[^>]+>", "", texte))
    texte = re.sub(r"^Recherche n° \S+ : ", "", texte)
    return texte[:1].upper() + texte[1:]


def proches(b: Bilan) -> list:
    """Faute de bonnes affaires, les annonces qui s'en approchent : jamais plus chères que
    d'habitude, et sans prix habituel seulement si l'on sait de quel article il s'agit."""
    return [(a, ev) for a, ev in autres(b)
            if (ev.remise >= 0 if ev else type_article(a.titre, a.marque))]


class ClientSite:
    def __init__(self, url: str, cle: str):
        if not url.startswith("https://"):
            raise ValueError("SITE_URL doit commencer par https://")
        self.url, self.cle = url.rstrip("/") + "/api/public/synchro", cle
        self.souci = ""

    def echanger(self, **corps) -> dict | None:
        """None si le site ne répond pas : on réessaiera au prochain passage."""
        try:
            r = requests.post(self.url, json=corps, headers={"X-Cle-Bot": self.cle},
                              timeout=30, allow_redirects=False)
            if r.status_code == 200:
                self.souci = ""
                return r.json()
            self.souci = ("il refuse la clé. Elle doit être la même dans Lovable et sur ce Mac."
                          if r.status_code == 401 else f"il répond une erreur ({r.status_code}).")
            log.error("Le site a refusé l'échange (%s)%s", r.status_code,
                      " : vérifie CLE_BOT" if r.status_code == 401 else "")
        except (requests.RequestException, ValueError) as e:
            self.souci = "il ne répond pas."
            log.error("Site injoignable (%s)", type(e).__name__)
        return None


class Memoire:
    """Le temps d'un passage, une page de Vinted déjà lue ne l'est pas deux fois,
    même si plusieurs personnes cherchent la même chose."""

    def __init__(self, client):
        self._client, self._pages = client, {}

    def __getattr__(self, nom):
        return getattr(self._client, nom)

    def rechercher(self, *demande):
        if demande not in self._pages:
            self._pages[demande] = self._client.rechercher(*demande)
        return self._pages[demande]


class BaseUtilisateur:
    """La base du bot vue par un utilisateur du site : ses choix à lui, mais les prix
    habituels, étoiles et pages déjà lus restent partagés."""

    def __init__(self, base, utilisateur: dict, ignorees: list[dict]):
        self._base, self.ecartees_vues = base, {}
        self._anti_arnaques = utilisateur.get("anti_arnaques", True)
        self._vendeurs = utilisateur.get("vendeurs_masques") or []
        self._ignorees = [{"id": int(x["vinted_id"]), "vendeur": x.get("vendeur") or "",
                           "titre": x.get("titre") or ""}
                          for x in ignorees if str(x["vinted_id"]).isdigit()]

    def __getattr__(self, nom):
        if nom in ("marche", "garder_marche", "vendeur", "garder_vendeur", "page", "garder_page"):
            return getattr(self._base, nom)
        raise AttributeError(nom)  # rien d'autre de la base Telegram ne doit servir ici

    def lire(self, cle: str, defaut: str = "") -> str:
        return ("1" if self._anti_arnaques else "0") if cle == "anti_arnaques" else defaut

    def ignorees(self) -> list[dict]:
        return self._ignorees

    def vendeurs_masques(self) -> list[str]:
        return self._vendeurs

    def noter_ecartee(self, annonce, raisons: list[str]):
        self.ecartees_vues[annonce.id] = (annonce, raisons)


class Site:
    def __init__(self, veilleur, client_site: ClientSite):
        self.veilleur, self.site = veilleur, client_site
        self._traitees: dict[str, float] = {}    # demande -> heure du dernier essai
        # Évite de renvoyer à chaque passage la même offre ou la même annonce écartée.
        self._envoyees: dict[tuple, tuple] = {}
        self._ecartees_vues: set[tuple] = set()
        self._dernier_passage = float("-inf")

    def tester(self) -> str:
        """Vide si le site répond, sinon l'explication."""
        return "" if self.site.echanger(leger=True) is not None else self.site.souci

    # --- appelé par la boucle du bot
    def passer(self):
        """Vérifie les recherches de tout le monde et dépose les nouvelles bonnes affaires."""
        etat = self.site.echanger()
        if etat is None:
            return
        self._preparer(etat)
        erreur = None
        # Au démarrage ou après une veille du Mac, on rattrape ce qui a été manqué.
        # Heure réelle : time.monotonic s'arrête quand un Mac dort.
        coupure = time.time() - self._dernier_passage > RATTRAPAGE_S
        for r in etat["recherches"]:
            if not r["active"] or self.utilisateurs[r["utilisateur"]].get("pause"):
                continue
            bilan, vue = self._lire(r, pages=PAGES if coupure else 1)
            choix = self._choisir(bilan, vue, affaires, sauf=self._connues(r, bilan))
            offres, ecartees = self._offres(r, vue, choix), self._ecartees(r, vue)
            if offres or ecartees:  # tout de suite, sans attendre les recherches suivantes
                self._deposer(offres, ecartees)
            erreur = bilan.erreur
            if isinstance(erreur, VintedInjoignable):
                break
        injoignable = isinstance(erreur, VintedInjoignable)
        if not injoignable:
            self._dernier_passage = time.time()
        self._deposer([], [], passage=not injoignable, vinted_ok=not injoignable)
        if etat["recherches"]:
            self.veilleur._noter(erreur, deja_dit=False)

    def repondre(self):
        """Traite ce que les utilisateurs viennent de demander sur le site."""
        limite = time.monotonic() - REESSAI_S
        self._traitees = {i: t for i, t in self._traitees.items() if t > limite}
        attente = (self.site.echanger(leger=True) or {}).get("demandes") or []
        if all(d["id"] in self._traitees for d in attente):
            return
        etat = self.site.echanger()
        if etat is None:
            return
        self._preparer(etat)
        recherches = {r["id"]: r for r in etat["recherches"]}
        for d in etat["demandes"]:
            if d["id"] in self._traitees:
                continue
            self._traitees[d["id"]] = time.monotonic()
            try:
                self._repondre(d, recherches)
            except Exception:
                log.exception("Erreur en traitant une demande du site")
                self._deposer([], [], reponses=[self._reponse(
                    d, "Oups, la recherche a échoué. Réessaie dans un moment.", ok=False)])

    # --- une demande
    def _repondre(self, d: dict, recherches: dict):
        if self.veilleur.attente > self.veilleur.intervalle:
            # Vinted vient de refuser : insister ne ferait que prolonger le blocage.
            self._deposer([], [], reponses=[self._reponse(
                d, "Vinted ne répond pas pour le moment. Réessaie un peu plus tard.", ok=False)])
            return
        if d["genre"] == "verifier":
            self._verifier(d, [r for r in recherches.values()
                               if r["active"] and r["utilisateur"] == d["utilisateur"]])
            return
        r = recherches.get(d["recherche_id"])
        if r is None:
            self._deposer([], [], reponses=[self._reponse(
                d, "Cette recherche n'existe plus.", ok=False)])
            return
        if d["genre"] in ("premiere", "annonces"):
            self._chercher_en_direct(d, r)
            return
        if d["genre"] == "autre_taille":
            r = {**r, "tailles": [d["taille"]], "texte": self._texte_precis(r["texte"], d)}
        liste = autres if d["genre"] == "autres" else toutes
        # « Autres annonces » : à chaque demande, les suivantes.
        deja = {vid for u, vid, genre in self._envoyees
                if u == r["utilisateur"] and genre == "autre"} if d["genre"] == "autres" else set()
        bilan, vue = self._lire(r)
        choix = self._choisir(bilan, vue, liste, sauf=deja)
        if d["genre"] == "autre_taille":
            message = autre_taille(bilan, len(choix)).replace("au-dessus", "ici")
            demande = d["id"]
        else:
            vues = sum(a.id in deja for a, _ in autres(bilan))
            message = suite(bilan, autres(bilan), vues, len(choix), True).partition("\n")[2]
            demande = None
        injoignable = bool(bilan.erreur and not bilan.lues)
        self._deposer(
            self._offres(r, vue, choix, "autre", demande), self._ecartees(r, vue),
            vinted_ok=not isinstance(bilan.erreur, VintedInjoignable),
            reponses=[self._reponse(d, message, ok=not injoignable)])
        self.veilleur._noter(bilan.erreur, deja_dit=True)

    def _chercher_en_direct(self, d: dict, r: dict):
        """Une recherche lancée sur le site : ses résultats arrivent au fur et à mesure."""
        self._raconter(r, "Je lis les annonces sur Vinted.")
        bilan, vue = self._lire(r, budget=BUDGET_PRIX)
        total = len(affaires(bilan))
        if total:
            self._raconter(r, f"{len(bilan.correspondent)} annonces lues, "
                              f"{compte_affaires(total)} à vérifier.")
        faites, nouvelles, connues = set(), 0, self._connues(r, bilan)
        while nouvelles < AFFAIRES_MAX:
            choix = self._choisir(bilan, vue, affaires, PAR_ENVOI, faites)
            if not choix:
                break
            faites |= {a.id for a, _ in choix}
            nouvelles += sum(a.id not in connues for a, _ in choix)
            self._deposer(self._offres(r, vue, choix), [])
        bilan.envoyees = len(faites)
        reste = []
        if len(faites) < ASSEZ_D_AFFAIRES:
            reste = self._offres(r, vue, self._choisir(bilan, vue, proches), "autre")
        message = premier_bilan(bilan).replace("que je t'ai envoyée", "vérifiée")
        self._deposer(reste, self._ecartees(r, vue),
                      vinted_ok=not isinstance(bilan.erreur, VintedInjoignable),
                      reponses=[self._reponse(d, message, ok=bool(bilan.lues or not bilan.erreur))],
                      bilans=[self._bilan(r, message)])
        self.veilleur._noter(bilan.erreur, deja_dit=True)

    @staticmethod
    def _bilan(r: dict, message: str) -> dict:
        return {"recherche_id": r["id"], "message": en_clair(message)[:1000]}

    def _raconter(self, r: dict, message: str):
        self._deposer([], [], bilans=[self._bilan(r, message)])

    def _verifier(self, d: dict, recherches: list[dict]):
        """« Vérifier maintenant » : une ligne par recherche."""
        offres, ecartees, lignes, total, erreur = [], [], [], 0, None
        for r in recherches:
            bilan, vue = self._lire(r, pages=1)
            choix = self._choisir(bilan, vue, affaires)
            erreur = bilan.erreur
            if isinstance(erreur, VintedInjoignable):
                break
            offres += self._offres(r, vue, choix)
            ecartees += self._ecartees(r, vue)
            total += len(choix)
            fait = compte_affaires(len(choix)) if choix else "aucune bonne affaire"
            lignes.append(f"{resume(bilan.recherche)} : {fait}"
                          + (f" ({_suspectes(bilan)})" if bilan.suspectes else ""))
        injoignable = isinstance(erreur, VintedInjoignable)
        if injoignable:
            debut = f"{_raison(erreur)} Réessaie un peu plus tard."
        elif not recherches:
            debut = "Tu n'as pas encore de recherche active."
        elif total:
            debut = f"{compte_affaires(total)} en ce moment."
        else:
            debut = "J'ai regardé Vinted : aucune bonne affaire en ce moment."
        self._deposer(offres, ecartees, vinted_ok=not injoignable,
                      reponses=[self._reponse(d, "\n".join([debut, *lignes]), ok=not injoignable)])
        if recherches:
            self.veilleur._noter(erreur, deja_dit=True)

    @staticmethod
    def _texte_precis(texte: str, d: dict) -> str:
        """Recherche sur la marque seule : on précise le type d'article de l'annonce."""
        requete = comprendre(texte)
        if not requete.types and d.get("marque") \
                and normaliser(requete.reste) == normaliser(d["marque"]):
            return " ".join([*comprendre(d.get("titre") or "").types[:1], texte])
        return texte

    @staticmethod
    def _reponse(d: dict, message: str, ok: bool = True) -> dict:
        return {"demande_id": d["id"], "statut": "faite" if ok else "echec",
                "message": en_clair(message)[:1500]}

    # --- une recherche
    def _preparer(self, etat: dict):
        self.utilisateurs = defaultdict(dict, {u["id"]: u for u in etat["utilisateurs"]})
        self.ignorees = defaultdict(list)
        for x in etat["ignorees"]:
            self.ignorees[x["utilisateur"]].append(x)
        self.recherches = {r["id"] for r in etat["recherches"]}
        self.memoire = Memoire(self.veilleur.client)

    def _lire(self, r: dict, pages: int = PAGES, budget: int = BUDGET
              ) -> tuple[Bilan, BaseUtilisateur]:
        filtres = {"plafond": r.get("plafond"), "mots": r.get("mots_exclus") or []}
        recherche = Recherche(r["texte"], r["tailles"], r["prix_max"], r["etat_min"], r["id"],
                              filtres)
        vue = BaseUtilisateur(self.veilleur.base, self.utilisateurs[r["utilisateur"]],
                              self.ignorees[r["utilisateur"]])
        return traiter(self.veilleur.c, vue, self.memoire, recherche, pages=pages,
                       alerter=False, nombre=PAR_PAGE, budget=budget), vue

    def _choisir(self, bilan: Bilan, vue, liste, nombre: int = PAR_RECHERCHE,
                 sauf=frozenset()) -> list:
        return self.veilleur.pour(vue, self.memoire).fiables(bilan, liste, nombre, sauf=sauf)

    def _connues(self, r: dict, bilan: Bilan) -> set[int]:
        """Les bonnes affaires que cette personne a déjà reçues, au même prix. Elles ne doivent
        pas prendre la place d'une nouvelle."""
        connues = set()
        for a, _ in affaires(bilan):
            prix, recherche = self._envoyees.get((r["utilisateur"], a.id, "affaire"), (None, None))
            # Une recherche supprimée a emporté ses offres : elles sont à redonner.
            if prix == a.prix and recherche in self.recherches:
                connues.add(a.id)
        return connues

    def _offres(self, r: dict, vue, choix: list, genre: str = "affaire",
                demande: str | None = None) -> list[dict]:
        offres = []
        for a, ev in choix:
            avis, note = vue.vendeur(a.vendeur_id, FRAICHEUR_H) or (None, None)
            photos = [p for p in ev.photos or [a.photo] if p.startswith("https://")]
            offres.append({
                "recherche_id": r["id"], "vinted_id": str(a.id), "genre": genre,
                "titre": (a.titre.strip() or "Sans titre")[:200], "marque": a.marque[:80],
                "taille": a.taille[:40], "etat": a.etat[:40], "prix": a.prix,
                "prix_habituel": round(ev.prix_marche, 2) or None, "nb_comparables": ev.nombre,
                "reference": ev.reference[:120], "photos": photos[:10], "url": a.url,
                "vendeur": a.vendeur[:80], "vendeur_note": note, "vendeur_avis": avis,
                "avertissement": ", ".join(ev.prudence)[:300],
                "trouvee_le": datetime.now(timezone.utc).isoformat(),
                **({"demande_id": demande} if demande else {}),
                "_cle": ((r["utilisateur"], a.id, genre), (a.prix, r["id"]))})
        return offres

    def _ecartees(self, r: dict, vue: BaseUtilisateur) -> list[dict]:
        return [{"recherche_id": r["id"], "vinted_id": str(a.id),
                 "titre": (a.titre.strip() or "Sans titre")[:200],
                 "prix": a.prix, "url": a.url, "raisons": raisons}
                for a, raisons in vue.ecartees_vues.values()
                if (r["id"], str(a.id)) not in self._ecartees_vues]

    def _deposer(self, offres: list[dict], ecartees: list[dict], **reste):
        """Envoie par lots ; la conclusion part avec le dernier, quand tout est arrivé."""
        while len(offres) > LOT or len(ecartees) > LOT:
            if not self._envoyer(offres[:LOT], ecartees[:LOT]):
                return
            offres, ecartees = offres[LOT:], ecartees[LOT:]
        self._envoyer(offres, ecartees, **reste)

    def _envoyer(self, offres: list[dict], ecartees: list[dict], **reste) -> bool:
        rep = self.site.echanger(
            offres=[{k: v for k, v in o.items() if k != "_cle"} for o in offres],
            ecartees=ecartees, **reste)
        if rep is None:
            return False
        refusees = {str(x["vinted_id"]) for x in rep.get("refusees", [])}
        if refusees:
            log.warning("Offres refusées par le site : %s", rep["refusees"][:5])
        # Retenues seulement une fois reçues : un envoi raté sera refait.
        self._ecartees_vues.update((e["recherche_id"], e["vinted_id"]) for e in ecartees)
        self._envoyees.update(o["_cle"] for o in offres if o["vinted_id"] not in refusees)
        return True
