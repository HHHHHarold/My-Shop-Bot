"""Dialogue Telegram : menu, questions à boutons, gestion des recherches et des alertes.

Logique pure (aucun appel réseau) : on lui donne un message ou un bouton, elle renvoie
la réponse à afficher.
"""
import html
import json
import re
import time
from dataclasses import dataclass, replace

from . import claviers
from .apprentissage import etat_au_dessus, mots_a_eviter, plafonds
from .claviers import Reponse, bouton, copier, lien, lignes
from .config import Recherche
from .requete import comprendre
from .scoring import message_negociation, normaliser, offres

MAINTENANT = "maintenant"
MISE_A_JOUR = "mise à jour"
ADRESSE_RADAR = "http://127.0.0.1:8321"


@dataclass
class AutreTaille:
    """Demande ponctuelle : la même recherche qu'une annonce, dans une autre taille."""
    recherche: Recherche
    annonce_id: int


@dataclass
class VoirAnnonces:
    """Demande ponctuelle : montrer les annonces d'une recherche, même déjà envoyées."""
    recherche: Recherche
    depart: int = 0
    autres: bool = False  # celles qui ne sont pas de bonnes affaires


AIDE = (
    "Je repère les bonnes affaires et je t'explique pourquoi. Le radar analyse les annonces que "
    "tu ajoutes. Quand la lecture de Vinted est active, je surveille aussi tes recherches : au "
    "moins 30 % sous le prix habituel.\n\n"
    "Sous chaque annonce :\n"
    "<b>Intéressé</b> : le lien et un message d'offre prêt à copier\n"
    "<b>Ignorer</b> : tu ne la vois plus, et j'apprends tes goûts\n"
    "<b>Moins cher</b> : trois offres à copier\n"
    "<b>Autre taille</b> : je cherche la même chose dans une autre taille\n\n"
    "Je n'achète rien et n'écris à personne : c'est toujours toi qui décides."
)

ARNAQUES_ACTIF = (
    "Anti-arnaques : <b>activé</b>\n\n"
    "J'additionne des indices. Un seul indice léger : je te montre l'annonce avec un "
    "avertissement. Plusieurs, ou un indice grave : je l'écarte.\n\n"
    "<b>Graves</b> : contact ou paiement hors de Vinted, contrefaçon annoncée, vendeur très "
    "mal noté.\n"
    "<b>Moyens</b> : aucun avis, moins de 4 étoiles, photos qui ne sont pas celles de "
    "l'article, même article en ligne plusieurs fois.\n"
    "<b>Légers</b> : une seule photo, description presque vide, main propre uniquement.\n\n"
    "Un prix bas ne compte jamais contre une annonce."
)

COLLECTE_COUPEE = (
    "La lecture automatique de Vinted est <b>coupée</b>. Je ne cherche plus d'annonces tout seul.\n\n"
    "Tes recherches et tes favoris sont gardés. Pour analyser une annonce, ajoute-la dans le radar."
)
COLLECTE_ACTIVE = (
    "La lecture automatique de Vinted est <b>active</b>. Je lis les nouvelles annonces et je "
    "t'alerte.\n\nVinted l'interdit dans ses conditions et peut bloquer ta connexion."
)
RE_LIEN_VINTED = re.compile(r"https?://(www\.)?vinted\.[a-z.]+/", re.IGNORECASE)

QUESTIONS = {
    "texte": "Que cherches-tu ? Écris la marque et le modèle, par exemple "
             "<i>Barbour Beaufort</i>.",
    "tailles": "Quelle taille ? Tu peux en choisir plusieurs, ou l'écrire.",
    "prix_max": "Quel prix maximum ? Touche un prix ou écris le tien.\n"
                "Dans tous les cas, je ne signale que les bonnes affaires : au moins 30 % sous "
                "le prix habituel, ou 20 % avec une belle marge de revente.",
    "etat_min": "Quel état au minimum ?",
}

VIDE = {"toutes", "tout", "aucun", "aucune", "peu importe", "non", "-", "0"}
ETATS_CHOIX = {"1": "Neuf sans étiquette", "2": "Très bon état", "3": "Bon état", "4": ""}
MOTS_ETATS = [("peu importe", "4"), ("tous", "4"), ("tres bon", "2"), ("bon", "3"), ("neuf", "1")]
RE_TAILLE = re.compile(r"^(xxs|xs|s|m|l|xl|xxl|xxxl|\d{2}([.,]5)?|w\d{2}(/l\d{2})?|t\d|\d{2}/\d{2})$",
                       re.IGNORECASE)


def lire_tailles(texte: str) -> list[str]:
    if texte.strip().lower() in VIDE:
        return []
    texte = re.sub(r"(\d),(5)\b", r"\1.\2", texte)  # 37,5 -> 37.5
    morceaux = re.split(r"[,;\s]+|\bou\b|\bet\b", texte, flags=re.IGNORECASE)
    return [m.strip().upper() for m in morceaux if m and m.strip()]


def lire_prix(texte: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", texte)
    if texte.strip().lower() in VIDE or not m:
        return None
    return float(m.group().replace(",", "."))


def lire_etat(texte: str) -> str | None:
    """« 2 », « 1 et 2 » ou « très bon état » -> état minimum. None si incompris.

    Avec plusieurs choix, on garde le plus souple : « 1 et 2 » accepte neuf et très bon état."""
    choix = re.findall(r"\b[1-4]\b", texte)
    if not choix:
        propre = normaliser(texte)
        choix = [c for mot, c in MOTS_ETATS if mot in propre][:1]
    return ETATS_CHOIX[max(choix)] if choix else None


def lire_rapide(texte: str) -> Recherche:
    """« Barbour Beaufort 50 max 80 » -> Recherche."""
    prix = None
    m = re.search(r"\b(?:max|maxi|maximum)\s*(\d+(?:[.,]\d+)?)\s*€?", texte, re.IGNORECASE)
    if m:
        prix = float(m.group(1).replace(",", "."))
        texte = texte[:m.start()] + texte[m.end():]
    mots = texte.split()
    tailles = []
    while len(mots) > 1 and RE_TAILLE.match(mots[-1]):
        tailles.insert(0, mots.pop().replace(",", ".").upper())
    return Recherche(texte=" ".join(mots), tailles=tailles, prix_max=prix)


def decrire(r: Recherche) -> str:
    morceaux = [f"<b>{html.escape(comprendre(r.texte).texte)}</b>"]
    morceaux.append("taille " + " ou ".join(map(html.escape, r.tailles)) if r.tailles
                    else "toutes tailles")
    morceaux.append(f"max {r.prix_max:.0f} €" if r.prix_max else "sans prix maximum")
    if r.etat_min:
        morceaux.append(f"{html.escape(r.etat_min).lower()} minimum")
    return " · ".join(morceaux)


def _lister(tailles: list[str]) -> str:
    return ", ".join(tailles).replace(".", ",")


def resume(r: Recherche) -> str:
    """Une recherche en une ligne de bouton."""
    prix = f"{r.prix_max:.0f} € max" if r.prix_max else "sans maximum"
    texte = comprendre(r.texte).texte
    texte = texte if len(texte) <= 30 else texte[:29] + "…"
    return " · ".join(x for x in (texte, _lister(r.tailles[:3]), prix) if x)


def _lien(a) -> str:
    return f'<a href="{html.escape(a["url"])}">{html.escape(a["titre"])}</a>'


class Conversation:
    """Reçoit un message ou un appui sur un bouton, renvoie ce qu'il faut afficher."""

    def __init__(self, base, mise_a_jour: bool = False, radar=None):
        self.base = base
        self.radar = radar              # fonction qui résume les décisions du radar
        self.mise_a_jour = mise_a_jour  # le lanceur sait-il installer une nouvelle version ?
        self.demande = None             # travail à confier au fil Vinted après la réponse
        self._dialogue = int(time.time()) % 100_000  # distingue les anciens boutons des actuels
        self._fermer()

    def _fermer(self):
        self.cle: str | None = None     # question en attente d'une réponse
        self.rid: int | None = None     # recherche en cours de modification (None : création)
        self.aid: int | None = None     # annonce concernée par « autre taille »
        self.brouillon: dict = {}
        self.categorie = "lettres"

    def _ouvrir(self, cle: str | None, **etat):
        self._fermer()
        self._dialogue += 1
        self.cle = cle
        for nom, valeur in etat.items():
            setattr(self, nom, valeur)

    def _menu(self) -> dict:
        return claviers.menu(self.base.lire("pause") == "1")

    def _dire(self, texte: str) -> Reponse:
        return Reponse(texte, self._menu())

    # --- messages tapés et menu
    def repondre(self, message: str) -> Reponse:
        return self._sans_collecte(self._repondre(message))

    def _repondre(self, message: str) -> Reponse:
        self.demande = None
        texte = message.strip()
        texte = claviers.commande_du_menu(texte)
        commande, _, reste = texte.partition(" ")
        commande = commande.lower().split("@")[0]  # /cherche@MonBot -> /cherche

        if RE_LIEN_VINTED.search(texte):
            self._fermer()
            return self._dire("Je n'ouvre pas les pages Vinted moi-même. Pour savoir si cette annonce "
                              "vaut le coup, colle ce lien dans le radar, sur l'ordinateur où tourne "
                              f"le bot :\n{ADRESSE_RADAR}/ajouter")
        if not commande.startswith("/"):
            if self.cle == "autre_taille":
                return self._autre_taille_ecrite(texte)
            if self.cle:
                return self._reponse_ecrite(texte)
            return self._proposer(texte)

        self._fermer()
        if commande == "/start":
            return self._dire("Bonjour ! Je repère les bonnes affaires pour toi. "
                              "Touche « Nouvelle recherche » pour commencer.")
        if commande in ("/aide", "/help", "/menu"):
            return self._aide()
        if commande == "/annuler":
            return self._dire("C'est annulé.")
        if commande == "/cherche":
            if reste.strip():
                return self._creer(lire_rapide(reste))
            self._ouvrir("texte")
            return self._question()
        if commande == "/liste":
            return self._liste()
        if commande == "/favoris":
            return self._favoris()
        if commande == "/stop":
            if not reste.strip().isdigit():
                return self._liste()
            if self.base.supprimer_recherche(int(reste)):
                return self._dire(f"Recherche n° {int(reste)} supprimée.")
            return self._dire("Je ne trouve pas ce numéro. Regarde « Mes recherches ».")
        if commande == "/pause":
            self.base.ecrire("pause", "1")
            return self._dire("C'est en pause, tu ne recevras plus d'alerte. "
                              "Touche « Relancer les alertes » quand tu veux.")
        if commande == "/reprise":
            self.base.ecrire("pause", "0")
            return self._dire("C'est reparti, je surveille." if self.base.collecte_active() else
                              "C'est relancé, mais la lecture de Vinted est coupée : touche « Aide » "
                              "pour la rallumer.")
        if commande == "/radar":
            return self._radar()
        if commande == "/collecte":
            return self._collecte()
        if commande == "/arnaques":
            return self._arnaques()
        if commande == "/maintenant":
            self.demande = MAINTENANT
            return self._dire("Je regarde Vinted, réponse dans une à deux minutes.")
        return self._aide()

    def _aide(self) -> Reponse:
        boutons = [[bouton(claviers.NOUVELLE, "m:cherche")], [bouton("Radar", "m:radar")],
                   [bouton("Lecture de Vinted : "
                           + ("active" if self.base.collecte_active() else "coupée"), "m:collecte")]]
        if self.mise_a_jour:
            boutons.append([bouton("Mettre à jour le bot", "m:maj")])
        return Reponse(AIDE, lignes(*boutons))

    # --- radar et lecture de Vinted
    def _radar(self) -> Reponse:
        return Reponse(self.radar() if self.radar else "Le radar n'est pas disponible ici.",
                       self._menu())

    def _collecte(self, remplace: bool = False) -> Reponse:
        if self.base.collecte_active():
            return Reponse(COLLECTE_ACTIVE, lignes([bouton("Couper", "m:collecte_non")]), remplace)
        return Reponse(COLLECTE_COUPEE, lignes([bouton("Ouvrir le radar", "m:radar")],
                                               [bouton("Rallumer", "m:collecte_oui")]), remplace)

    def _sans_collecte(self, reponse: Reponse) -> Reponse:
        """Lecture coupée : dire que rien n'est cherché, au lieu de promettre une réponse."""
        if self.demande in (None, MISE_A_JOUR) or self.base.collecte_active():
            return reponse
        creee, self.demande = self.demande, None
        coupee = self._collecte(reponse.remplace)
        if isinstance(creee, Recherche):
            coupee.texte = (f"C'est noté (recherche n° {creee.id}) :\n{decrire(creee)}\n\n"
                            + coupee.texte)
        return coupee

    def _arnaques(self, remplace: bool = False) -> Reponse:
        if self.base.lire("anti_arnaques", "1") == "1":
            return Reponse(ARNAQUES_ACTIF, lignes(
                [bouton("Voir les dernières écartées", "m:ecartees")],
                [bouton("Désactiver", "m:arnaques_non")]), remplace)
        return Reponse("Anti-arnaques : <b>désactivé</b>\n\nJe te montre toutes les annonces, "
                       "sans regarder qui vend.",
                       lignes([bouton("Activer", "m:arnaques_oui")]), remplace)

    def _ecartees(self) -> Reponse:
        ecartees = self.base.ecartees()
        if not ecartees:
            return self._dire("Je n'ai rien écarté pour l'instant.")
        return self._dire("Les dernières annonces écartées, et pourquoi :\n\n" + "\n\n".join(
            f"{_lien(e)} · {e['prix']:.0f} €\n→ {html.escape(', '.join(e['raisons']))}"
            for e in ecartees))

    def _proposer(self, texte: str) -> Reponse:
        """Texte libre : sans doute une recherche, mais on demande avant."""
        r = lire_rapide(texte)
        propre = comprendre(r.texte).texte
        if not propre:
            return self._aide()
        self._ouvrir("proposition", brouillon={"texte": r.texte, "complete": r})
        return Reponse(f"Je cherche « <b>{html.escape(propre)}</b> » pour toi ?",
                       lignes([self._choix("Oui", "oui"), self._choix("Non", "annuler")]))

    # --- appuis sur les boutons
    def appuyer(self, etiquette: str) -> Reponse:
        return self._sans_collecte(self._appuyer(etiquette))

    def _appuyer(self, etiquette: str) -> Reponse:
        self.demande = None
        famille, _, reste = etiquette.partition(":")
        if famille == "q":
            dialogue, cle, valeur = reste.split(":", 2)
            if dialogue != str(self._dialogue) or cle != self.cle:
                return Reponse(bulle="Cette question n'est plus en cours. Sers-toi du menu en bas.")
            return self._reponse_bouton(valeur)
        if famille == "a":
            action, aid, *valeur = reste.split(":", 2)
            return self._annonce(action, int(aid), valeur[0] if valeur else "")
        if famille == "r":
            action, rid, *valeur = reste.split(":")
            return self._recherche(action, int(rid), int(valeur[0]) if valeur else 0)
        if reste == "cherche":
            return self.repondre("/cherche")
        if reste == "liste":
            self._fermer()
            return replace(self._liste(), remplace=True)
        if reste == "ecartees":
            return self._ecartees()
        if reste == "radar":
            return self._radar()
        if reste == "collecte":
            return self._collecte()
        if reste in ("collecte_oui", "collecte_non"):
            self.base.ecrire("collecte", "1" if reste == "collecte_oui" else "0")
            return self._collecte(remplace=True)
        if reste in ("arnaques_oui", "arnaques_non"):
            self.base.ecrire("anti_arnaques", "1" if reste == "arnaques_oui" else "0")
            return self._arnaques(remplace=True)
        if reste == "maj" and self.mise_a_jour:
            self.demande = MISE_A_JOUR
            return Reponse("Je me mets à jour et je reviens dans une petite minute.",
                           remplace=True)
        return Reponse(bulle="Ce bouton ne sert plus.")

    # --- questions (nouvelle recherche, ou réglage d'une recherche existante)
    def _choix(self, texte: str, valeur: str) -> dict:
        return bouton(texte, f"q:{self._dialogue}:{self.cle}:{valeur}")

    def _question(self, remplace: bool = False) -> Reponse:
        rangees = []
        if self.cle == "tailles":
            choisies = self.brouillon.get("tailles", [])
            prefixe = f"q:{self._dialogue}:tailles"
            rangees = claviers.tailles(self.categorie, prefixe, choisies)
            rangees.append([self._choix(f"Valider : {_lister(choisies)}"[:60], "ok")]
                           if choisies else [self._choix("Toutes les tailles", "toutes")])
        elif self.cle == "prix_max":
            rangees = claviers.par_rangees(
                [self._choix(f"{p} €", str(p)) for p in (20, 30, 50, 80, 100, 150)], 3)
            rangees.append([self._choix("Pas de maximum", "aucun")])
        elif self.cle == "etat_min":
            rangees = claviers.par_rangees(
                [self._choix("Neuf", "1"), self._choix("Très bon état", "2"),
                 self._choix("Bon état", "3"), self._choix("Peu importe", "4")], 2)
        rangees.append([self._choix("Annuler", "annuler")])
        return Reponse(QUESTIONS[self.cle], lignes(*rangees), remplace)

    def _reponse_bouton(self, valeur: str) -> Reponse:
        if valeur == "annuler":
            rid = self.rid
            self._fermer()
            if rid is not None:
                return self._recherche("voir", rid)
            return Reponse("C'est annulé.", remplace=True)
        if self.cle == "proposition":
            r = self.brouillon.pop("complete")
            if r.tailles or r.prix_max:  # « Barbour 50 max 80 » : tout est déjà dit
                return self._creer(r, remplace=True)
            self.cle = "texte"
            return self._suite(self.brouillon["texte"], remplace=True)
        if self.cle == "tailles" and valeur[0] in "+=":
            if valeur[0] == "=":
                self.categorie = valeur[1:]
            else:
                choisies = self.brouillon.setdefault("tailles", [])
                choisies.remove(valeur[1:]) if valeur[1:] in choisies else \
                    choisies.append(valeur[1:])
            return self._question(remplace=True)
        lu = {"tailles": lambda: self.brouillon.get("tailles", []) if valeur == "ok" else [],
              "prix_max": lambda: lire_prix(valeur),
              "etat_min": lambda: ETATS_CHOIX[valeur]}[self.cle]()
        return self._suite(lu, remplace=True)

    def _reponse_ecrite(self, texte: str) -> Reponse:
        if self.cle == "proposition":  # autre texte à la place d'un oui ou d'un non
            return self._proposer(texte)
        if self.cle == "texte":
            if not comprendre(texte).texte:
                return self._question()
            return self._suite(texte)
        if self.cle == "tailles":
            return self._suite(lire_tailles(texte))
        if self.cle == "prix_max":
            prix = lire_prix(texte)
            if prix is None and texte.lower() not in VIDE:
                return self._question()
            return self._suite(prix)
        etat = lire_etat(texte)
        return self._question() if etat is None else self._suite(etat)

    def _suite(self, valeur, remplace: bool = False) -> Reponse:
        """Range la réponse, puis pose la question suivante ou termine."""
        cle = self.cle
        if self.rid is not None:
            rid = self.rid
            self._fermer()
            r = self.base.recherche(rid)
            if r is None:
                return Reponse("Cette recherche n'existe plus.", remplace=remplace)
            setattr(r, cle, valeur)
            if cle == "prix_max":
                r.filtres.pop("plafond", None)  # le nouveau choix l'emporte
            self.base.modifier_recherche(r)
            return self._fiche(r, "C'est modifié.\n\n", remplace)
        self.brouillon[cle] = valeur
        ordre = list(QUESTIONS)
        if cle != ordre[-1]:
            self.cle = ordre[ordre.index(cle) + 1]
            if self.cle == "tailles":
                self.categorie = claviers.categorie(self.brouillon["texte"])
            return self._question(remplace)
        return self._creer(Recherche(**self.brouillon), remplace)

    def _creer(self, r: Recherche, remplace: bool = False) -> Reponse:
        self._fermer()
        if not comprendre(r.texte).texte:
            return self._dire("Il me faut au moins une marque, par exemple Barbour.")
        r.id = self.base.ajouter_recherche(r)
        self.demande = r
        return Reponse(f"C'est noté (recherche n° {r.id}) :\n{decrire(r)}\n\n"
                       "Je regarde Vinted, réponse dans une à deux minutes. "
                       "Ensuite je surveille en continu.", remplace=remplace)

    # --- mes recherches
    def _liste(self) -> Reponse:
        recherches = self.base.recherches()
        if not recherches:
            return Reponse("Tu n'as pas encore de recherche.",
                           lignes([bouton(claviers.NOUVELLE, "m:cherche")]))
        pause = "\nLes alertes sont en pause." if self.base.lire("pause") == "1" else ""
        boutons = [[bouton(resume(r), f"r:voir:{r.id}")] for r in recherches[:90]]
        return Reponse(f"Tes recherches. Touche celle que tu veux voir ou régler.{pause}",
                       lignes(*boutons))

    def _fiche(self, r: Recherche, debut: str = "", remplace: bool = True) -> Reponse:
        appris = []
        if r.filtres.get("plafond"):
            appris.append(f"rien au-dessus de {r.filtres['plafond']} €")
        if r.filtres.get("mots"):
            appris.append("sans : " + html.escape(", ".join(r.filtres["mots"])))
        texte = f"{debut}{decrire(r)}" + (f"\n{' · '.join(appris)}" if appris else "")
        return Reponse(texte, lignes(
            *claviers.voir(r.id, affaires=1, autres=1),
            [bouton("Taille", f"r:tailles:{r.id}"), bouton("Prix", f"r:prix_max:{r.id}"),
             bouton("État", f"r:etat_min:{r.id}")],
            [bouton("Oublier ce que je n'aimais pas", f"r:oublier:{r.id}")] if appris else [],
            [bouton("Supprimer", f"r:suppr:{r.id}"), bouton("Retour", "m:liste")]),
            remplace)

    def _recherche(self, action: str, rid: int, depart: int = 0) -> Reponse:
        r = self.base.recherche(rid)
        if r is None:
            return Reponse(bulle="Cette recherche n'existe plus.")
        if action == "voir":
            return self._fiche(r)
        if action in ("annonces", "autres"):
            self.demande = VoirAnnonces(r, depart, autres=action == "autres")
            return Reponse("Je vais chercher les annonces, une petite minute.")
        if action in ("tailles", "prix_max", "etat_min"):
            self._ouvrir(action, rid=rid, brouillon={"tailles": list(r.tailles)},
                         categorie=claviers.categorie(r.texte, r.tailles[0] if r.tailles else ""))
            return self._question(remplace=True)
        if action == "oublier":
            r.filtres = {}
            self.base.modifier_recherche(r)
            return self._fiche(r, "C'est oublié.\n\n")
        if action == "suppr":
            return Reponse(f"Supprimer cette recherche ?\n{decrire(r)}", lignes(
                [bouton("Oui, supprimer", f"r:suppr_oui:{rid}"),
                 bouton("Non, garder", f"r:voir:{rid}")]), remplace=True)
        if action == "suppr_oui":
            self.base.supprimer_recherche(rid)
            return Reponse("Recherche supprimée.",
                           lignes([bouton("Mes recherches", "m:liste")]), remplace=True)
        return Reponse(bulle="Ce bouton ne sert plus.")

    # --- boutons sous une alerte
    def _favoris(self) -> Reponse:
        favoris = self.base.favoris()
        if not favoris:
            return self._dire("Rien pour l'instant. Touche « Intéressé » sous une annonce "
                              "pour la retrouver ici.")
        texte = "\n".join(f"{i}. {_lien(a)} · <b>{a['prix']:.0f} €</b>"
                          for i, a in enumerate(favoris, 1))
        numeros = [bouton(str(i), f"a:revoir:{a['id']}") for i, a in enumerate(favoris, 1)]
        return Reponse(f"Tes favoris\n\n{texte}\n\nTouche un numéro pour préparer ton offre.",
                       lignes(*claviers.par_rangees(numeros, 5)))

    def _annonce(self, action: str, aid: int, valeur: str) -> Reponse:
        a = self.base.annonce(aid)
        if a is None:
            return Reponse(bulle="Je ne retrouve plus cette annonce.")
        if action in ("oui", "revoir"):
            if action == "oui":
                self.base.noter(aid, "oui")
            return self._offre_simple(a)
        if action == "retirer":
            self.base.noter(aid, None)
            return Reponse(f"{_lien(a)}\nRetirée de tes favoris.", remplace=True)
        if action == "offre":
            return self._negocier(a)
        if action in ("taille", "ecrire", "ts", "suivre"):
            return self._autre_taille(a, action, valeur)
        return self._ignorer(a, action, valeur)

    def _offre_simple(self, a) -> Reponse:
        offre = (offres(a["prix"]) or [round(a["prix"])])[0]
        message = message_negociation(a["titre"], offre)
        return Reponse(
            f"{_lien(a)}\n\nPropose <b>{offre} €</b> au lieu de {a['prix']:.0f} € :\n"
            f"<code>{html.escape(message)}</code>\n\n"
            "1. Copie le message\n2. Ouvre l'annonce et colle-le au vendeur",
            lignes([copier("Copier le message", message)],
                   [lien("Ouvrir l'annonce", a["url"])],
                   [bouton("Proposer moins", f"a:offre:{a['id']}"),
                    bouton("Retirer", f"a:retirer:{a['id']}")]))

    def _negocier(self, a) -> Reponse:
        choix = offres(a["prix"])
        if not choix:
            return Reponse(bulle="Le prix est déjà au plus bas.")
        noms = ["Douce", "Normale", "Osée"]
        boutons = [[copier(f"{nom} : {o} €", message_negociation(a["titre"], o))]
                   for nom, o in zip(noms, choix)]
        return Reponse(
            f"{_lien(a)}, affichée <b>{a['prix']:.0f} €</b>\n\n"
            "Choisis ton offre : le message se copie tout seul. "
            "Ouvre ensuite l'annonce et colle-le au vendeur.",
            lignes(*boutons, [lien("Ouvrir l'annonce", a["url"])]))

    def _autre_taille(self, a, action: str, valeur: str) -> Reponse:
        prefixe = f"a:ts:{a['id']}"
        if action == "ecrire":
            self._ouvrir("autre_taille", aid=a["id"])
            return Reponse("Écris la taille, par exemple <i>W32/L34</i> ou <i>37,5</i>.")
        if action == "suivre":
            return self._suivre(a, valeur)
        if valeur.startswith("+"):
            return self._lancer_taille(a, valeur[1:], remplace=True)
        cat = valeur[1:] if valeur.startswith("=") else \
            claviers.categorie(f"{a['titre']} {a['recherche_texte'] or ''}", a["taille"] or "")
        return Reponse(f"{_lien(a)}\nQuelle taille veux-tu ?", lignes(
            *claviers.tailles(cat, prefixe),
            [bouton("Écrire une autre taille", f"a:ecrire:{a['id']}")]),
            remplace=action == "ts")

    def _autre_taille_ecrite(self, texte: str) -> Reponse:
        a, tailles = self.base.annonce(self.aid), lire_tailles(texte)
        if a is None or len(tailles) != 1 or len(tailles[0]) > 12:
            return Reponse("Écris une seule taille, par exemple <i>M</i> ou <i>37,5</i>.")
        self._fermer()
        return self._lancer_taille(a, tailles[0])

    def _pour_taille(self, a, taille: str) -> Recherche:
        """La recherche d'origine de l'annonce, avec une autre taille."""
        r = self.base.recherche(a["recherche_id"])
        texte = a["recherche_texte"] or a["marque"]
        requete = comprendre(texte)
        # Recherche sur la marque seule : on précise le type d'article de l'annonce.
        if not requete.types and normaliser(requete.reste) == normaliser(a["marque"] or ""):
            types = comprendre(a["titre"]).types
            texte = " ".join([*types[:1], texte])
        return Recherche(texte, [taille], r.prix_max if r else None,
                         r.etat_min if r else "", a["recherche_id"], r.filtres if r else {})

    def _lancer_taille(self, a, taille: str, remplace: bool = False) -> Reponse:
        r = self._pour_taille(a, taille)
        self.demande = AutreTaille(r, a["id"])
        return Reponse(f"Je cherche « {html.escape(comprendre(r.texte).texte)} » en taille "
                       f"{html.escape(taille.replace('.', ','))}, réponse dans une minute environ.",
                       remplace=remplace)

    def _suivre(self, a, taille: str) -> Reponse:
        r = self._pour_taille(a, taille)
        r.id, r.filtres = None, dict(r.filtres)
        if any((x.texte, x.tailles) == (r.texte, r.tailles)
               for x in self.base.recherches()):
            return Reponse(bulle="Je surveille déjà cette taille.")
        r.id = self.base.ajouter_recherche(r)
        if not self.base.collecte_active():
            return Reponse(f"C'est noté (recherche n° {r.id}) :\n{decrire(r)}\n\n{COLLECTE_COUPEE}")
        return Reponse(f"C'est noté, je te préviens (recherche n° {r.id}) :\n{decrire(r)}",
                       claviers.regler(r.id))

    def _ignorer(self, a, action: str, valeur: str) -> Reponse:
        """« Ignorer » puis, si tu veux, la raison : elle devient une règle visible."""
        aid, titre = a["id"], f"<s>{html.escape(a['titre'])}</s>"
        r = self.base.recherche(a["recherche_id"])
        annuler = [bouton("Annuler", f"a:annuler:{aid}")]

        if action == "annuler":
            self._annuler_regle(a, r)
            self.base.noter(aid, None)
            return Reponse(a["message"], claviers.alerte(aid), remplace=True,
                           bulle="C'est annulé.")
        if a["regle"]:  # une raison a déjà été donnée (double appui)
            return Reponse(bulle="C'est déjà noté.")
        if action == "non":
            self.base.noter(aid, "non")
            raisons = []
            if r and plafonds(a["prix"]):
                raisons.append(bouton("Trop cher", f"a:cher:{aid}"))
            if r and mots_a_eviter(a["titre"], a["marque"], r.texte):
                raisons.append(bouton("Pas mon style", f"a:style:{aid}"))
            if r and etat_au_dessus(a["etat"]):
                raisons.append(bouton("Trop usé", f"a:use:{aid}"))
            if a["vendeur"]:
                raisons.append(bouton("Ce vendeur", f"a:vendeur:{aid}"))
            return Reponse(f"{titre}\nTu ne la verras plus. Pourquoi ? (facultatif, "
                           "ça m'aide à mieux choisir)", lignes(
                *claviers.par_rangees(raisons, 2),
                [bouton("Juste celle-ci", f"a:juste:{aid}"), *annuler]), remplace=True)
        if action == "juste":
            return Reponse(f"{titre}\nTu ne la verras plus.", lignes(annuler), remplace=True)

        regle = None
        if action == "vendeur" and a["vendeur"]:
            self.base.masquer_vendeur(a["vendeur"])
            regle = {"type": "vendeur"}
            fait = f"Plus aucune annonce de {html.escape(a['vendeur'])}."
        elif r is None:
            return Reponse(bulle="Cette recherche n'existe plus.")
        elif action == "cher" and not valeur:
            return Reponse(f"{titre}\nQuel est ton maximum pour cette recherche ?", lignes(
                [bouton(f"{p} €", f"a:cher:{aid}:{p}") for p in plafonds(a["prix"])], annuler),
                remplace=True)
        elif action == "style" and not valeur:
            mots = mots_a_eviter(a["titre"], a["marque"], r.texte)
            return Reponse(f"{titre}\nQuel mot ne veux-tu plus voir dans cette recherche ?",
                           lignes(*claviers.par_rangees(
                               [bouton(m[:30], f"a:style:{aid}:{i}") for i, m in enumerate(mots)],
                               3), annuler), remplace=True)
        elif action == "cher":
            regle = {"type": "plafond", "avant": r.filtres.get("plafond")}
            r.filtres["plafond"] = int(valeur)
            fait = f"Rien au-dessus de {int(valeur)} € pour cette recherche."
        elif action == "style":
            mot = mots_a_eviter(a["titre"], a["marque"], r.texte)[int(valeur)]
            mots = r.filtres.setdefault("mots", [])
            regle = {"type": "mot", "mot": mot if mot not in mots else None}
            if mot not in mots:
                mots.append(mot)
            fait = f"Plus d'annonce avec « {html.escape(mot)} » pour cette recherche."
        elif action == "use" and etat_au_dessus(a["etat"]):
            regle = {"type": "etat", "avant": r.etat_min}
            r.etat_min = etat_au_dessus(a["etat"])
            fait = f"Seulement « {r.etat_min.lower()} » ou mieux pour cette recherche."
        if regle is None:
            return Reponse(bulle="Ce bouton ne sert plus.")
        if r:
            self.base.modifier_recherche(r)
        self.base.noter(aid, "non", regle)
        return Reponse(f"{titre}\n{fait}", lignes(annuler), remplace=True)

    def _annuler_regle(self, a, r: Recherche | None):
        regle = json.loads(a["regle"] or "{}")
        if regle.get("type") == "vendeur":
            self.base.masquer_vendeur(a["vendeur"], masque=False)
        if r is None:
            return
        if regle.get("type") == "plafond":
            r.filtres["plafond"] = regle["avant"]
        elif regle.get("type") == "mot" and regle["mot"] in r.filtres.get("mots", []):
            r.filtres["mots"].remove(regle["mot"])
        elif regle.get("type") == "etat":
            r.etat_min = regle["avant"]
        self.base.modifier_recherche(r)
