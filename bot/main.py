"""Une passe : chercher, scorer, envoyer sur Telegram les annonces intéressantes.

Usage :
    python -m bot.main                  # toutes les recherches (config.yaml + Telegram)
    python -m bot.main --limite 1       # seulement la première recherche
    python -m bot.main --essai          # affiche les alertes sans rien envoyer
    python -m bot.main --test           # envoie un message de test sur Telegram
"""
import argparse
import logging

from . import config as cfg
from .collecte import ClientVinted, ErreurCollecte, filtrer_tailles
from .db import Base
from .scoring import correspond, decider, etat_suffisant
from .telegram import envoyer, formater

log = logging.getLogger("bot")


def passe(c, base: Base, client: ClientVinted, recherches: list, essai: bool = False) -> int:
    """Lance chaque recherche une fois et envoie les alertes. Renvoie le nombre envoyé."""
    r = c.reglages
    envoyees = 0
    for recherche in recherches:
        log.info("Recherche « %s » pour %s", recherche.texte, recherche.profil)
        try:
            annonces = client.rechercher(recherche.texte, r.get("annonces_par_recherche", 48))
        except ErreurCollecte as e:
            log.error("%s : on passe à la suite", e)
            continue

        # Comparables : annonces qui contiennent tous les mots cherchés, toutes tailles.
        comparables = [a for a in annonces if correspond(a, recherche.texte)]
        candidates = [a for a in filtrer_tailles(comparables, recherche.tailles)
                      if etat_suffisant(a.etat, recherche.etat_min)]
        log.info("%d annonces, %d correspondent, %d à la bonne taille et au bon état",
                 len(annonces), len(comparables), len(candidates))

        vues = ecartees = 0
        for a in candidates:
            if base.deja_vue(a.id):
                vues += 1
                continue
            ev = decider(a, comparables, recherche.prix_max, r, c.etats_bonus)
            if ev is None:
                ecartees += 1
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
                envoyees += 1
        log.info("Écartées : %d déjà vues, %d trop chères ou pas assez intéressantes",
                 vues, ecartees)

    log.info("Terminé : %d alerte(s) envoyée(s)", envoyees)
    return envoyees


def lancer(limite: int | None = None, essai: bool = False) -> int:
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
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.test:
        c = cfg.charger()
        ok = envoyer(c.telegram_token, c.telegram_chat_id,
                     "✅ Test du bot Vinted : la liaison Telegram fonctionne.")
        log.info("Message de test %s", "envoyé" if ok else "NON envoyé")
        raise SystemExit(0 if ok else 1)
    lancer(args.limite, args.essai)


if __name__ == "__main__":
    main()
