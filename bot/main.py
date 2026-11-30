"""Une passe : chercher, scorer, envoyer sur Telegram les annonces intéressantes.

Usage :
    python -m bot.main                  # toutes les recherches de config.yaml
    python -m bot.main --limite 1       # seulement la première recherche
    python -m bot.main --essai          # affiche les alertes sans rien envoyer
"""
import argparse
import logging

from . import config as cfg
from .collecte import ClientVinted, ErreurCollecte, filtrer_tailles
from .db import Base
from .scoring import evaluer
from .telegram import envoyer, formater

log = logging.getLogger("bot")


def lancer(limite: int | None = None, essai: bool = False) -> int:
    c = cfg.charger()
    r = c.reglages
    client = ClientVinted(c.domaine, r.get("pause_entre_requetes_s", 6))
    base = Base(c.db_path)
    envoyees = 0

    for recherche in c.recherches[:limite]:
        log.info("Recherche « %s » pour %s", recherche.texte, recherche.profil)
        try:
            annonces = client.rechercher(recherche.texte, r.get("annonces_par_recherche", 48))
        except ErreurCollecte as e:
            log.error("%s : on passe à la suite", e)
            continue

        # Comparables : toutes les annonces de la marque trouvées, toutes tailles.
        comparables = [a for a in annonces if recherche.marque.lower() in a.marque.lower()]
        candidates = filtrer_tailles(comparables, recherche.tailles)
        log.info("%d annonces, %d de la marque, %d à la bonne taille",
                 len(annonces), len(comparables), len(candidates))

        for a in candidates:
            if base.deja_vue(a.id):
                continue
            ev = evaluer(a, comparables, r, c.etats_bonus)
            if not ev or not ev.interessante:
                if not essai:
                    base.enregistrer(a, recherche.profil, ev)
                continue
            texte = formater(ev, recherche.profil)
            if essai:
                print(texte, "\n" + "-" * 40)
                continue
            ok = envoyer(c.telegram_token, c.telegram_chat_id, texte, a.photo)
            if ok:  # en cas d'échec, l'annonce sera retentée au prochain passage
                base.enregistrer(a, recherche.profil, ev, envoyee=True)
                envoyees += 1

    log.info("Terminé : %d alerte(s) envoyée(s)", envoyees)
    return envoyees


def main():
    p = argparse.ArgumentParser(description="Bot Vinted, une passe de recherche")
    p.add_argument("--limite", type=int, help="nombre de recherches à lancer")
    p.add_argument("--essai", action="store_true", help="affiche sans envoyer ni enregistrer")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    lancer(args.limite, args.essai)


if __name__ == "__main__":
    main()
