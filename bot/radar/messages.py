"""Texte d'une alerte, commun au simulateur et à Telegram."""
from datetime import datetime

from .modeles import Annonce, TypeDonnee
from .regles import Decision, argent, nombre
from .texte import domaine_approuve


def age(publication: datetime, maintenant: datetime) -> str:
    heures = max(0, int((maintenant - publication).total_seconds() // 3600))
    if heures < 1:
        return "moins d'une heure"
    return f"{heures} h" if heures < 48 else f"{heures // 24} jours"


def message_alerte(a: Annonce, d: Decision, motif: str, recu: datetime, domaines: frozenset,
                   jumelles: list[int]) -> dict:
    devise = d.profil.p.devise
    article = " · ".join(x for x in (a.marque, a.modele, a.variante,
                                     f"taille {a.taille}" if a.taille else a.dimensions) if x)
    prix = argent(a.prix.montant, a.devise)
    lignes = ["[DONNÉE FICTIVE] " + a.titre if a.type == TypeDonnee.SYNTHETIQUE else a.titre, article, "",
              f"Prix {prix}, coût complet {argent(d.cout, devise)}",
              f"Marge prudente {argent(d.marge, devise)} ({nombre(d.rendement_pct)} %)",
              f"Confiance {d.confiance}, {d.cote.n} ventes comparables"]
    if a.date_publication and a.date_publication_fiable:
        lignes.append(f"Publiée il y a {age(a.date_publication, recu)}")
    lignes += ["", f"{motif}. {d.motifs[0].texte}"]
    lignes += [f"Attention : {m.texte}" for m in d.motifs if m.code in ("FRAIS_ESTIMES", "PRIX_DISPERSES")]
    if jumelles:
        lignes.append(f"Attention : doublon probable de l'annonce n° {', '.join(map(str, jumelles))}.")
    lignes.append("L'authenticité n'est pas vérifiée.")
    ouvrable = bool(a.url) and domaine_approuve(a.url, domaines)
    if a.url and not ouvrable:
        lignes.append("Lien non ouvrable : ce site n'est pas dans la liste approuvée.")
    return {"texte": "\n".join(lignes), "lien": a.url if ouvrable else ""}
