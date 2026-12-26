"""Commandes du radar : python -m bot.radar <commande>."""
import argparse
import json
import logging
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from . import demo
from .config import PORT, ErreurConfig, charger
from .export import exporter
from .importation import importer, preparer_annonce
from .mesures import Mesures
from .modeles import ErreurValidation, TypeDonnee
from .notification import Facteur
from .pipeline import Pipeline
from .stockage import BaseRadar


def _arguments() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bot.radar", description="Radar de bonnes affaires")
    p.add_argument("--base", help="autre fichier de base")
    s = p.add_subparsers(dest="commande", required=True)
    s.add_parser("demo", help="démo hors ligne : quatre décisions expliquées")
    for nom, aide in (("lancer", "page locale et envoi des alertes"), ("web", "page locale seule"),
                      ("envois", "envoi des alertes seul")):
        c = s.add_parser(nom, help=aide)
        c.add_argument("--demo", action="store_true", help="avec la base de démonstration")
        c.add_argument("--port", type=int, default=PORT)
    s.choices["envois"].add_argument("--parent", type=int, help=argparse.SUPPRESS)
    s.choices["envois"].add_argument("--une-fois", action="store_true", help="vide la file puis s'arrête")
    c = s.add_parser("importer", help="importe un fichier CSV ou JSONL")
    c.add_argument("genre", choices=["annonces", "comparables", "taux"])
    c.add_argument("fichier", type=Path)
    c.add_argument("--historique", action="store_true", help="n'envoie aucune alerte")
    c = s.add_parser("ajouter", help="ajoute une annonce, écrite en JSON")
    c.add_argument("json", help="""exemple : '{"url": "https://www.vinted.fr/items/1", "titre": "…"}'""")
    c = s.add_parser("rejouer", help="recalcule les décisions, sans aucun envoi")
    c.add_argument("--annonce", type=int)
    c = s.add_parser("exporter", help="exporte les décisions en CSV")
    c.add_argument("fichier", type=Path)
    c.add_argument("--tout", action="store_true", help="aussi les anciennes décisions")
    s.add_parser("mesures", help="temps de traitement mesurés")
    return p


def _lancer(args, config) -> int:
    """La page dans ce programme, l'envoi des alertes dans un autre."""
    commande = [sys.executable, "-m", "bot.radar", "--base", str(config.base), "envois",
                "--parent", str(os.getpid())]
    facteur = subprocess.Popen(commande + (["--demo"] if args.demo else []), cwd=demo.RACINE)
    try:
        _web(args, config)
    finally:
        facteur.terminate()
        facteur.wait(timeout=30)
    return 0


def _web(args, config):
    import uvicorn

    from .web import creer
    def recherches():
        from ..config import charger as reglages_du_bot
        from ..db import Base
        chemin = reglages_du_bot().db_path
        if not Path(chemin).is_file():
            return []
        bot = Base(chemin)
        try:
            return bot.recherches()
        finally:
            bot.cx.close()

    print(f"Radar prêt : ouvre http://127.0.0.1:{args.port} (Ctrl + C pour arrêter)", flush=True)
    # L'adresse n'est pas réglable : la page n'a pas de mot de passe et doit rester locale.
    uvicorn.run(creer(config, args.demo, None if args.demo else recherches), host="127.0.0.1",
                port=args.port, log_level="warning", access_log=False, server_header=False,
                timeout_graceful_shutdown=3)


def _envois(args, config):
    fini = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: fini.set())
    facteur = Facteur(BaseRadar(config.base), config)
    if args.une_fois:
        print(f"{facteur.vider()} envoi(s) traité(s).")
        return
    # Si la page s'arrête brutalement, l'envoi s'arrête aussi au lieu de rester seul.
    facteur.boucle(lambda: not fini.is_set() and args.parent in (None, os.getppid()))


def main(argv: list[str] | None = None) -> int:
    args = _arguments().parse_args(argv)
    niveau = logging.WARNING if args.commande == "demo" else logging.INFO
    logging.basicConfig(level=niveau, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = charger(args.base)
        if args.commande == "demo":
            demo.lancer(config, Path(args.base) if args.base else demo.BASE_DEMO).fermer()
            return 0
        if getattr(args, "demo", False):
            config = demo.config_demo(config, Path(args.base) if args.base else demo.BASE_DEMO)
        if args.commande in ("lancer", "web"):
            if args.demo:
                base = BaseRadar(config.base)
                demo.charger(base, config)
                base.fermer()
            (_lancer if args.commande == "lancer" else _web)(args, config)
            return 0
        if args.commande == "envois":
            _envois(args, config)
            return 0
        base = BaseRadar(config.base)
        pipeline, mesures = Pipeline(base, config), Mesures(base)
        if args.commande == "importer":
            r = importer(pipeline, args.genre, args.fichier.read_bytes(), args.fichier.name,
                         historique=args.historique, mesures=mesures)
            print(f"{r.total} lignes : {r.acceptees} acceptées, {r.doublons} déjà connues, "
                  f"{len(r.erreurs)} invalides.")
            for ligne, motif in r.erreurs:
                print(f"  ligne {ligne} : {motif}")
            if r.avertissement:
                print(r.avertissement)
            if r.verdicts:
                print("Décisions : " + ", ".join(f"{demo.NOMS[k]} {v}" for k, v in sorted(r.verdicts.items())))
        elif args.commande == "ajouter":
            brut = json.loads(args.json, parse_float=str)
            r = pipeline.recevoir(preparer_annonce(brut, TypeDonnee.MANUEL))
            print(demo.expliquer(base, r.annonce_id))
        elif args.commande == "rejouer":
            ids = [args.annonce] if args.annonce else \
                [x[0] for x in base.cx.execute("SELECT id FROM annonces ORDER BY id").fetchall()]
            changes = 0
            for aid in ids:
                avant, r = base.annonce(aid), pipeline.rejouer(aid)
                if avant and avant["verdict"] != r.verdict:
                    changes += 1
                    print(f"n° {aid} : {demo.NOMS[avant['verdict']]} devient {demo.NOMS[r.verdict]}")
            print(f"{len(ids)} annonces recalculées, {changes} décisions changées. Aucune alerte envoyée.")
        elif args.commande == "exporter":
            with open(args.fichier, "w", encoding="utf-8", newline="") as f:
                f.writelines(exporter(base, args.tout))
            print(f"Décisions écrites dans {args.fichier}")
        elif args.commande == "mesures":
            print(json.dumps(mesures.resume(), ensure_ascii=False, indent=2))
        base.fermer()
        return 0
    except (ErreurValidation, ErreurConfig) as e:
        print(f"Erreur : {e}", file=sys.stderr)
    except json.JSONDecodeError:
        print("Erreur : JSON invalide", file=sys.stderr)
    except OSError as e:
        print(f"Erreur : {e.strerror or e} {e.filename or ''}".strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
