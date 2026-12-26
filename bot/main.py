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
import os
from dataclasses import dataclass, field

from . import claviers
from . import config as cfg
from .apprentissage import ecartee
from .collecte import Annonce, ClientVinted, ErreurCollecte, VintedInjoignable, filtrer_tailles
from .confiance import Confiance
from .config import Recherche
from .db import Base
from .marche import Marche
from .requete import comprendre
from .montage import montage
from .scoring import Evaluation, a_signaler, etat_suffisant, evaluer, normaliser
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
    ecartees: int = 0  # ignorées par toi, ou contraires à ce que tu as dit en ignorant
    suspectes: int = 0  # arnaques possibles
    envoyees: int = 0
    ids_envoyes: set[int] = field(default_factory=set)
    deja_envoyees: int = 0
    erreur: ErreurCollecte | None = None  # dernière requête restée sans réponse

    def retirer(self, ids: set[int]):
        """Retire des candidates les annonces jugées suspectes."""
        self.candidates = [x for x in self.candidates if x[0].id not in ids]
        self.suspectes += len(ids)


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


def envoyer_alerte(c, base: Base, client, ev: Evaluation, recherche: Recherche,
                   envoyee: bool = True) -> bool:
    """Envoie une annonce avec ses boutons. En cas d'échec, elle sera retentée plus tard.

    envoyee=False : montrée à ta demande, elle pourra encore faire l'objet d'une alerte."""
    a = ev.annonce
    texte = formater(ev, recherche.prix_max)
    connue = base.annonce(a.id)
    clavier = claviers.alerte(a.id, favori=bool(connue and connue["avis"] == "oui"))
    if not envoyer(c.telegram_token, c.telegram_chat_id, texte,
                   montage(client, ev.photos) or a.photo, clavier):
        return False
    base.enregistrer(a, recherche, ev, envoyee=envoyee, message=texte)
    return True


def traiter(c, base: Base, client: ClientVinted, recherche: Recherche, essai: bool = False,
            pages: int = 1, alerter: bool = True) -> Bilan:
    """Lance une recherche, envoie ses alertes (sauf alerter=False) et renvoie son bilan."""
    r = c.reglages
    bilan = Bilan(recherche)
    traitees: set[int] = set()
    ignorees = base.ignorees()
    ids_ignores = {x["id"] for x in ignorees}
    articles_ignores = {(x["vendeur"], normaliser(x["titre"])) for x in ignorees if x["vendeur"]}
    vendeurs = set(base.vendeurs_masques())
    confiance = Confiance(base, client)
    suspectes: set[int] = set()
    marche = Marche(base, client)
    for variante in comprendre(recherche.texte).variantes():
        log.info("Recherche « %s »", variante.texte)
        annonces, erreur = _lire_pages(client, variante.texte,
                                       r.get("annonces_par_recherche", 48), pages)
        bilan.erreur = erreur or bilan.erreur
        bilan.lues += len(annonces)
        confiance.observer(annonces)

        comparables = [a for a in annonces if variante.correspond(a)]
        nouvelles = [a for a in comparables if a.id not in traitees]
        traitees.update(a.id for a in nouvelles)
        a_la_taille = filtrer_tailles(nouvelles, recherche.tailles)
        en_bon_etat = [a for a in a_la_taille if etat_suffisant(a.etat, recherche.etat_min)]
        candidates = [a for a in en_bon_etat if a.id not in ids_ignores
                      and not ecartee(a, recherche, vendeurs, articles_ignores)]
        bilan.ecartees += len(en_bon_etat) - len(candidates)
        bilan.correspondent += nouvelles
        bilan.bonne_taille += a_la_taille
        log.info("%d annonces, %d correspondent, %d à la bonne taille et au bon état",
                 len(annonces), len(comparables), len(candidates))

        for a in candidates:
            semblables, reference = marche.comparables(a, variante, comparables)
            ev = evaluer(a, semblables, r, c.etats_bonus, reference)
            bilan.candidates.append((a, ev))
            if confiance.deja_suspecte(a):
                suspectes.add(a.id)
                continue
            if not alerter:
                continue
            if base.deja_envoyee(a.id):
                bilan.deja_envoyees += 1
                continue
            if not a_signaler(ev, recherche.prix_max):
                if not essai:
                    base.enregistrer(a, recherche)
                continue
            verdict = confiance.verifier(a, ev)
            if verdict.reporte:
                continue
            if verdict.suspecte:
                suspectes.add(a.id)
                if not essai:
                    base.enregistrer(a, recherche)
                continue
            if essai:
                print(formater(ev), "\n" + "-" * 40)
                continue
            if envoyer_alerte(c, base, client, ev, recherche):
                bilan.envoyees += 1
                bilan.ids_envoyes.add(a.id)
        if isinstance(marche.erreur, VintedInjoignable):
            erreur = bilan.erreur = marche.erreur
        if isinstance(erreur, VintedInjoignable):
            break
    bilan.retirer(suspectes)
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
    if not base.collecte_active():
        log.info("Lecture de Vinted coupée : rallume-la sur Telegram avec /collecte")
        return []
    client = ClientVinted(c.domaine, c.reglages.get("pause_entre_requetes_s", 6), base.collecte_active)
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
        c = cfg.charger()
        if not (os.path.exists(c.db_path) and Base(c.db_path).collecte_active()):
            print("Lecture de Vinted coupée : rien à vérifier.")
            return
        try:
            annonces = ClientVinted(c.domaine, autorisee=lambda: True).rechercher("Barbour")
        except ErreurCollecte as e:
            raise SystemExit(f"Non : {e}")
        if not annonces:
            raise SystemExit("Non : Vinted répond, mais sans aucune annonce")
        print(f"Oui : {len(annonces)} annonces lues.")
        return
    if args.test:
        c = cfg.charger()
        ok = envoyer(c.telegram_token, c.telegram_chat_id,
                     "Test du bot Vinted : la liaison Telegram fonctionne.")
        log.info("Message de test %s", "envoyé" if ok else "NON envoyé")
        raise SystemExit(0 if ok else 1)
    lancer(args.limite, args.essai)


if __name__ == "__main__":
    main()
