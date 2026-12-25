"""Une passe : chercher, scorer, envoyer sur Telegram les annonces intéressantes.

Usage :
    python -m bot.main                  # toutes les recherches (config.yaml + Telegram)
    python -m bot.main --limite 1       # seulement la première recherche
    python -m bot.main --essai          # affiche les alertes sans rien envoyer
    python -m bot.main --test           # envoie un message de test sur Telegram
    python -m bot.main --verifier       # Vinted accepte-t-il cet ordinateur ?
"""
import argparse
import logging
from dataclasses import dataclass, field

from . import config as cfg
from .collecte import Annonce, ClientVinted, ErreurCollecte, VintedInjoignable, filtrer_tailles
from .config import Recherche
from .db import Base
from .requete import comprendre
from .scoring import Evaluation, decider, etat_suffisant, evaluer
from .telegram import envoyer, formater

log = logging.getLogger("bot")


@dataclass
class Bilan:
    """Ce qu'a donné une recherche, étape par étape, pour pouvoir l'expliquer."""
    recherche: Recherche
    lues: int = 0
    correspondent: list[Annonce] = field(default_factory=list)
    bonne_taille: list[Annonce] = field(default_factory=list)
    # à la bonne taille et au bon état, avec le prix du marché quand il est connu
    candidates: list[tuple[Annonce, Evaluation | None]] = field(default_factory=list)
    envoyees: int = 0
    deja_envoyees: int = 0
    erreur: ErreurCollecte | None = None  # dernière requête restée sans réponse


def _lire_pages(client, texte: str, nombre: int, pages: int
                ) -> tuple[list[Annonce], ErreurCollecte | None]:
    """Renvoie les annonces lues (sans doublon) et l'erreur éventuelle."""
    annonces: dict[int, Annonce] = {}
    for page in range(1, pages + 1):
        try:
            lot = client.rechercher(texte, nombre, page)
        except ErreurCollecte as e:
            log.error("%s", e)
            return list(annonces.values()), e
        nouvelles = [a for a in lot if a.id not in annonces]
        if not nouvelles:
            break
        annonces.update((a.id, a) for a in nouvelles)
    return list(annonces.values()), None


def traiter(c, base: Base, client: ClientVinted, recherche: Recherche, essai: bool = False,
            pages: int = 1) -> Bilan:
    """Lance une recherche, envoie ses alertes et renvoie son bilan."""
    r = c.reglages
    bilan = Bilan(recherche)
    traitees: set[int] = set()
    for variante in comprendre(recherche.texte).variantes():
        log.info("Recherche « %s » pour %s", variante.texte, recherche.profil)
        annonces, erreur = _lire_pages(client, variante.texte,
                                       r.get("annonces_par_recherche", 48), pages)
        bilan.erreur = erreur or bilan.erreur
        bilan.lues += len(annonces)

        # Comparables : même marque et même type d'article, toutes tailles. On ne mélange
        # pas les types, sinon un t-shirt paraît bradé à côté des cardigans.
        comparables = [a for a in annonces if variante.correspond(a)]
        nouvelles = [a for a in comparables if a.id not in traitees]
        traitees.update(a.id for a in nouvelles)
        a_la_taille = filtrer_tailles(nouvelles, recherche.tailles)
        candidates = [a for a in a_la_taille if etat_suffisant(a.etat, recherche.etat_min)]
        bilan.correspondent += nouvelles
        bilan.bonne_taille += a_la_taille
        log.info("%d annonces, %d correspondent, %d à la bonne taille et au bon état",
                 len(annonces), len(comparables), len(candidates))

        for a in candidates:
            bilan.candidates.append((a, evaluer(a, comparables, r, c.etats_bonus)))
            if base.deja_envoyee(a.id):
                bilan.deja_envoyees += 1
                continue
            ev = decider(a, comparables, recherche.prix_max, r, c.etats_bonus)
            if ev is None:
                if not essai:
                    base.enregistrer(a, recherche.profil)
                continue
            texte = formater(ev, recherche.profil)
            if essai:
                print(texte, "\n" + "-" * 40)
                continue
            ok = envoyer(c.telegram_token, c.telegram_chat_id, texte, a.photo)
            if ok:  # en cas d'échec, l'annonce sera retentée au prochain passage
                base.enregistrer(a, recherche.profil, ev, envoyee=True)
                bilan.envoyees += 1
        if isinstance(erreur, VintedInjoignable):
            break
    return bilan


def passe(c, base: Base, client: ClientVinted, recherches: list,
          essai: bool = False) -> list[Bilan]:
    """Lance chaque recherche une fois, envoie les alertes et renvoie les bilans."""
    bilans: list[Bilan] = []
    for r in recherches:
        panne = bilans[-1].erreur if bilans else None
        if isinstance(panne, VintedInjoignable):  # pas la peine d'essayer les suivantes
            bilans.append(Bilan(r, erreur=panne))
        else:
            bilans.append(traiter(c, base, client, r, essai))
    log.info("Terminé : %d alerte(s) envoyée(s)", sum(b.envoyees for b in bilans))
    return bilans


def lancer(limite: int | None = None, essai: bool = False) -> list[Bilan]:
    c = cfg.charger()
    base = Base(c.db_path)
    client = ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6))
    recherches = c.recherches + base.recherches()
    if not recherches:
        log.info("Aucune recherche : crée-en une sur Telegram avec /cherche")
    return passe(c, base, client, recherches[:limite], essai)


def main():
    p = argparse.ArgumentParser(description="Bot Vinted, une passe de recherche")
    p.add_argument("--limite", type=int, help="nombre de recherches à lancer")
    p.add_argument("--essai", action="store_true", help="affiche sans envoyer ni enregistrer")
    p.add_argument("--test", action="store_true", help="envoie un message de test sur Telegram")
    p.add_argument("--verifier", action="store_true",
                   help="vérifie que Vinted accepte cet ordinateur, sans rien envoyer")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.verifier:
        try:
            annonces = ClientVinted().rechercher("Barbour")
        except ErreurCollecte as e:
            raise SystemExit(f"Non : {e}")
        if not annonces:
            raise SystemExit("Non : Vinted répond, mais sans aucune annonce")
        print(f"Oui : {len(annonces)} annonces lues.")
        return
    if args.test:
        c = cfg.charger()
        ok = envoyer(c.telegram_token, c.telegram_chat_id,
                     "✅ Test du bot Vinted : la liaison Telegram fonctionne.")
        log.info("Message de test %s", "envoyé" if ok else "NON envoyé")
        raise SystemExit(0 if ok else 1)
    lancer(args.limite, args.essai)


if __name__ == "__main__":
    main()
