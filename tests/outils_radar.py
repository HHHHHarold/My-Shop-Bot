"""Fabrique d'annonces, de ventes et de profils pour les tests du radar."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from bot.radar.config import ConfigRadar
from bot.radar.modeles import Annonce, Comparable, Profil, valider
from bot.radar.notification import Facteur
from bot.radar.pipeline import Pipeline
from bot.radar.stockage import BaseRadar

ARTICLE = {"categorie": "Vestes", "marque": "Barbour", "modele": "Bedale", "variante": "marine",
           "taille": "M", "etat": "tres_bon"}
SANS_OBJET = {"statut": "non_applicable"}


def connu(v):
    return {"montant": str(v), "statut": "connu"}


def estime(v):
    return {"montant": str(v), "statut": "estime", "nature": "hypothese", "origine": "mon estimation"}


class Radar:
    """Une base neuve et de quoi la remplir. Par défaut : coût 60, revente nette 90."""

    def __init__(self, dossier, **reglages):
        self.config = replace(ConfigRadar(base=dossier / "radar.db"), **reglages)
        self.decalage = timedelta(0)
        self.ouvrir()

    def horloge(self):
        return datetime.now(timezone.utc) + self.decalage

    def ouvrir(self):
        """Comme un redémarrage : nouvelle connexion, rien gardé en mémoire."""
        self.base = BaseRadar(self.config.base)
        self.pipeline = Pipeline(self.base, self.config, self.horloge)

    def profil(self, nom="Bedale", actif=True, **champs):
        d = {"nom": nom, **{k: ARTICLE[k] for k in ("categorie", "marque", "modele", "variante")},
             "tailles": ["M"], "budget_max": "100", "commissions": SANS_OBJET, "port_sortant": connu(10),
             "autres_sortie": SANS_OBJET, **champs}
        pid = self.base.garder_profil(valider(Profil, d))
        self.base.activer_profil(pid, actif)
        return pid

    def ventes(self, prix, prefixe="V", **champs):
        for i, p in enumerate(prix):
            d = {"id": f"{prefixe}{i}", "type": "import", "reference": f"ref {prefixe}{i}",
                 "date": (datetime.now(timezone.utc) - timedelta(days=5 + i)).date().isoformat(),
                 "statut": "VENDU", "marche": "FR", "devise": "EUR", "prix": str(p), "base": "convenu",
                 "provenance": "test", **ARTICLE, **champs}
            self.base.garder_comparable(valider(Comparable, d))

    @staticmethod
    def brut(numero="1", prix=50, **champs):
        return {"source": "test", "type": "import", "id_source": numero, "titre": "Barbour Bedale marine",
                "pays": "FR", "devise": "EUR", "prix": prix if isinstance(prix, dict) else connu(prix), "port_entrant": connu(5),
                "protection": connu(5), "taxes_douane": SANS_OBJET, "remise_en_etat": SANS_OBJET,
                "autres_achat": SANS_OBJET, **ARTICLE, **champs}

    def recevoir(self, numero="1", prix=50, historique=False, **champs):
        return self.pipeline.recevoir(valider(Annonce, self.brut(numero, prix, **champs)),
                                      historique=historique)

    def decision(self, r):
        return self.base.decisions(self.base.annonce(r.annonce_id)["passage_id"])[0]

    def codes(self, r):
        return {m["code"] for m in self.decision(r)["motifs"]}

    def compter(self, table):
        return self.base.cx.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def facteur(self, canal):
        return Facteur(self.base, self.config, {canal.nom: canal}, self.horloge)


def dec(x):
    return None if x is None else Decimal(str(x))
