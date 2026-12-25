"""Dialogue Telegram : créer, lister et supprimer des recherches précises.

Logique pure (aucun appel réseau) : on lui donne un message, elle renvoie la réponse.
"""
import html
import re

from .config import Recherche
from .requete import comprendre
from .scoring import ORDRE_ETATS, normaliser

AIDE = (
    "Je cherche pour toi les annonces Vinted qui collent à tes recherches.\n\n"
    "/cherche : nouvelle recherche, je te pose les questions\n"
    "/cherche Barbour Beaufort 50 max 80 : tout d'un coup\n"
    "/cherche Sézane Nina S max 60 pour Louise\n"
    "/liste : tes recherches\n"
    "/stop 3 : supprime la recherche n° 3\n"
    "/pause et /reprise : couper ou relancer les alertes\n"
    "/maintenant : vérifier Vinted tout de suite\n"
    "/annuler : abandonner la question en cours"
)

QUESTIONS = [
    ("texte", "Quelle marque et quel modèle ? Par exemple : <i>Barbour Beaufort</i>"),
    ("tailles", "Quelle taille ? Par exemple <i>50</i>, <i>M ou L</i>, <i>W32/L34</i>, "
                "<i>37,5</i>. Réponds <i>toutes</i> si peu importe."),
    ("prix_max", "Prix maximum en euros ? Par exemple <i>80</i>. Réponds <i>aucun</i> pour "
                 "n'être alerté que des vraies bonnes affaires (30 % sous le prix habituel)."),
    ("etat_min", "État minimum ? Un seul chiffre.\n1 · neuf\n2 · très bon état ou mieux\n"
                 "3 · bon état ou mieux\n4 · peu importe"),
    ("profil", "C'est pour qui ? Par exemple <i>Harold</i> ou <i>Louise</i>."),
]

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


def lire_rapide(texte: str, profil_defaut: str) -> Recherche:
    """« Barbour Beaufort 50 max 80 pour Louise » -> Recherche."""
    profil = profil_defaut
    m = re.search(r"\bpour\s+(\S+)", texte, re.IGNORECASE)
    if m:
        profil = m.group(1).capitalize()
        texte = texte[:m.start()] + texte[m.end():]
    prix = None
    m = re.search(r"\b(?:max|maxi|maximum)\s*(\d+(?:[.,]\d+)?)\s*€?", texte, re.IGNORECASE)
    if m:
        prix = float(m.group(1).replace(",", "."))
        texte = texte[:m.start()] + texte[m.end():]
    mots = texte.split()
    tailles = []
    while len(mots) > 1 and RE_TAILLE.match(mots[-1]):
        tailles.insert(0, mots.pop().replace(",", ".").upper())
    return Recherche(texte=" ".join(mots), profil=profil, tailles=tailles, prix_max=prix)


def decrire(r: Recherche) -> str:
    morceaux = [f"<b>{html.escape(comprendre(r.texte).texte)}</b>"]
    morceaux.append("taille " + " ou ".join(map(html.escape, r.tailles)) if r.tailles
                    else "toutes tailles")
    morceaux.append(f"max {r.prix_max:.0f} €" if r.prix_max else "bonnes affaires seulement")
    if r.etat_min:
        morceaux.append(f"{html.escape(r.etat_min).lower()} minimum")
    morceaux.append(f"pour {html.escape(r.profil)}")
    return " · ".join(morceaux)


class Conversation:
    def __init__(self, base, profil_defaut: str = "Harold"):
        self.base = base
        self.profil_defaut = profil_defaut
        self.etape: int | None = None
        self.brouillon: dict = {}
        self.nouvelle: Recherche | None = None  # créée par le dernier message, à lancer

    def repondre(self, message: str) -> str:
        self.nouvelle = None
        texte = message.strip()
        commande, _, reste = texte.partition(" ")
        commande = commande.lower().split("@")[0]  # /cherche@MonBot -> /cherche

        if commande in ("/start", "/aide", "/help"):
            self.etape = None
            return AIDE
        if commande == "/annuler":
            self.etape = None
            return "C'est annulé."
        if commande == "/cherche":
            if reste.strip():
                return self._enregistrer(lire_rapide(reste, self.profil_defaut))
            self.etape, self.brouillon = 0, {}
            return QUESTIONS[0][1]
        if commande == "/liste":
            self.etape = None
            recherches = self.base.recherches()
            if not recherches:
                return "Aucune recherche pour l'instant. Envoie /cherche pour en créer une."
            lignes = [f"{r.id} · {decrire(r)}" for r in recherches]
            if self.base.lire("pause") == "1":
                lignes.append("\n⏸ Alertes en pause, /reprise pour relancer.")
            return "\n".join(lignes)
        if commande == "/stop":
            self.etape = None
            if not reste.strip().isdigit():
                return "Donne le numéro de la recherche, par exemple /stop 3 (voir /liste)."
            if self.base.supprimer_recherche(int(reste)):
                return f"Recherche n° {int(reste)} supprimée."
            return "Je ne trouve pas ce numéro. Regarde /liste."
        if commande == "/pause":
            self.base.ecrire("pause", "1")
            return "⏸ Alertes en pause. /reprise pour relancer."
        if commande == "/reprise":
            self.base.ecrire("pause", "0")
            return "▶️ Alertes relancées."

        if self.etape is not None and not texte.startswith("/"):
            return self._question_suivante(texte)
        return "Je n'ai pas compris. " + AIDE

    def _question_suivante(self, reponse: str) -> str:
        cle = QUESTIONS[self.etape][0]
        if cle == "texte":
            if not comprendre(reponse).texte:
                return QUESTIONS[0][1]
            self.brouillon["texte"] = reponse
        elif cle == "tailles":
            self.brouillon["tailles"] = lire_tailles(reponse)
        elif cle == "prix_max":
            self.brouillon["prix_max"] = lire_prix(reponse)
        elif cle == "etat_min":
            etat = lire_etat(reponse)
            if etat is None:
                return "Réponds par 1, 2, 3 ou 4.\n" + QUESTIONS[self.etape][1]
            self.brouillon["etat_min"] = etat
        elif cle == "profil":
            self.brouillon["profil"] = reponse.split()[0].capitalize() if reponse else \
                self.profil_defaut

        self.etape += 1
        if self.etape < len(QUESTIONS):
            return QUESTIONS[self.etape][1]
        self.etape = None
        return self._enregistrer(Recherche(**self.brouillon))

    def _enregistrer(self, r: Recherche) -> str:
        if not comprendre(r.texte).texte:
            return "Il me faut au moins une marque. Exemple : /cherche Barbour Beaufort 50 max 80"
        if r.etat_min and r.etat_min not in ORDRE_ETATS:
            r.etat_min = ""
        r.id = self.base.ajouter_recherche(r)
        self.nouvelle = r
        return (f"✅ Recherche n° {r.id} enregistrée :\n{decrire(r)}\n\n"
                "🔎 Je regarde Vinted tout de suite, réponse dans une minute environ. "
                "Ensuite je surveille en continu. /liste pour tout voir.")
