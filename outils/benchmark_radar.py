"""Mesure la vitesse du radar dans des conditions réelles : la page locale et l'envoi des alertes
tournent dans deux programmes séparés, sur une base SQLite posée sur le disque.

    python outils/benchmark_radar.py                 # 10 000 annonces, 50 par seconde (4 minutes)
    python outils/benchmark_radar.py --annonces 1000 # essai rapide

Les demandes partent à heure fixe, même si la précédente n'a pas fini : une lenteur se voit donc
dans les chiffres au lieu de ralentir le générateur.
"""
import argparse
import http.client
import json
import os
import platform
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from bot.radar.mesures import resumer  # noqa: E402
from bot.radar.modeles import Comparable, Profil, valider  # noqa: E402
from bot.radar.stockage import BaseRadar  # noqa: E402

MODELES = [f"Modele {x}" for x in "ABCDEFGHIJ"]
VARIANTES, TAILLES = ["marine", "olive", "noir"], ["S", "M", "L"]
SANS_OBJET = {"statut": "non_applicable"}


def connu(v):
    return {"montant": f"{v:.2f}", "statut": "connu"}


def preparer(base: BaseRadar, alea: random.Random) -> dict:
    """20 profils : 10 précis et 10 plus larges qui les recouvrent. 5 400 comparables."""
    commun = {"categorie": "Vestes", "marque": "Marque Test", "budget_max": "150", "commissions": connu(0),
              "port_sortant": SANS_OBJET, "autres_sortie": connu(2)}
    for i, m in enumerate(MODELES):
        for d in ({"nom": f"Precis {i}", "modele": m, "variante": "marine", "tailles": ["M"]},
                  {"nom": f"Large {i}", "modele": m, "tailles": ["S", "M", "L"], "marge_min": "30"}):
            base.activer_profil(base.garder_profil(valider(Profil, {**commun, **d})), True)
    jour, n = datetime.now(timezone.utc).date(), 0
    for m in MODELES:
        for v in VARIANTES:
            for t in TAILLES:
                for _ in range(60):
                    n += 1
                    base.garder_comparable(valider(Comparable, {
                        "id": f"C{n}", "type": "synthetique", "reference": f"C{n}", "provenance": "benchmark",
                        "date": (jour - timedelta(days=alea.randint(1, 220))).isoformat(),
                        "statut": alea.choices(["VENDU", "AFFICHE", "INVENDU"], [70, 20, 10])[0], "marche": "FR",
                        "devise": "EUR", "prix": f"{alea.gauss(110, 10):.2f}", "base": "convenu",
                        "categorie": "Vestes", "marque": "Marque Test", "modele": m, "variante": v, "taille": t,
                        "etat": "tres_bon"}))
    return {"profils": 20, "comparables": n}


def annonce(i: int, alea: random.Random) -> dict:
    a = {"type": "synthetique", "source": "banc", "id_source": str(i), "url": f"https://exemple.invalid/a/{i}",
         "titre": f"Veste test {i}", "categorie": "Vestes", "marque": "Marque Test", "modele": alea.choice(MODELES),
         "variante": alea.choice(VARIANTES), "taille": alea.choice(TAILLES), "etat": "tres_bon", "pays": "FR",
         "devise": "EUR", "prix": connu(alea.uniform(25, 45)), "port_entrant": connu(5), "protection": connu(3),
         "taxes_douane": SANS_OBJET, "remise_en_etat": SANS_OBJET, "autres_achat": SANS_OBJET}
    sorte = alea.choices(["bonne", "chere", "budget", "taille", "lot", "hors", "port", "etat", "variante"],
                         [35, 15, 5, 5, 5, 5, 15, 10, 5])[0]
    a |= {"bonne": {}, "chere": {"prix": connu(alea.uniform(80, 130))}, "budget": {"prix": connu(300)},
          "taille": {"taille": "XXL"}, "lot": {"titre": f"Lot de vestes {i}"}, "hors": {"categorie": "Sacs"},
          "port": {"port_entrant": {}}, "etat": {"etat": ""}, "variante": {"variante": ""}}[sorte]
    return a


def evenements(nombre: int, alea: random.Random) -> list[dict]:
    """Les annonces, plus 8 % de doublons, 2 % de baisses de prix et 1 % de lignes invalides."""
    base = [annonce(i, alea) for i in range(nombre)]
    tout = [(i, a) for i, a in enumerate(base)]
    for i in alea.sample(range(nombre), nombre * 8 // 100):
        tout.append((i + alea.uniform(1, 500), {**base[i], "url": base[i]["url"] + "?utm_source=banc"}))
    for i in alea.sample(range(nombre), nombre * 2 // 100):
        prix = float(base[i]["prix"]["montant"]) * 0.4
        tout.append((i + alea.uniform(501, 900), {**base[i], "prix": connu(prix)}))
    for i in alea.sample(range(nombre), nombre // 100):
        tout.append((i + 0.5, {**base[i], "id_source": f"x{i}", "url": "", "devise": "ZZZ"}))
    return [a for _, a in sorted(tout, key=lambda x: x[0])]


def envoyer(port: int, liste: list[dict], debit: float, fils: int = 8) -> tuple[list, float]:
    file, sorties = queue.Queue(), []

    def ouvrier():
        cx = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        while (x := file.get()) is not None:
            prevu, corps = x
            try:
                cx.request("POST", "/api/annonces", corps, {"Content-Type": "application/json"})
                rep = cx.getresponse()
                r = json.loads(rep.read())
                sorties.append((r["genre"], r["duree_us"], int((time.perf_counter() - prevu) * 1e6)))
            except Exception as e:
                sorties.append(("panne", None, type(e).__name__))
                cx.close()
    ouvriers = [threading.Thread(target=ouvrier) for _ in range(fils)]
    [o.start() for o in ouvriers]
    debut = time.perf_counter()
    for i, a in enumerate(liste):
        prevu = debut + i / debit
        time.sleep(max(0, prevu - time.perf_counter()))
        file.put((prevu, json.dumps(a)))
    [file.put(None) for _ in ouvriers]
    [o.join() for o in ouvriers]
    return sorties, len(liste) / (time.perf_counter() - debut)


def machine(dossier: Path) -> dict:
    processeur = platform.processor() or platform.machine()
    if Path("/proc/cpuinfo").exists():
        processeur = next((x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                           if x.startswith("model name")), processeur)
    import sqlite3
    return {"systeme": platform.platform(), "processeur": processeur, "coeurs": os.cpu_count(),
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "dossier": str(dossier),
            "journal": "WAL, synchronous=FULL"}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--annonces", type=int, default=10_000)
    p.add_argument("--debit", type=float, default=50)
    p.add_argument("--echauffement", type=int, default=500)
    p.add_argument("--port", type=int, default=8399)
    p.add_argument("--graine", type=int, default=1)
    p.add_argument("--sortie", type=Path)
    args = p.parse_args()
    alea = random.Random(args.graine)
    dossier = Path(tempfile.mkdtemp(prefix="bench-radar-", dir=RACINE))  # sur le vrai disque
    chemin = dossier / "radar.db"
    programme = None
    try:
        base = BaseRadar(chemin)
        contenu = preparer(base, alea)
        env = {**os.environ, "RADAR_TELEGRAM": "non"}
        programme = subprocess.Popen([sys.executable, "-m", "bot.radar", "--base", str(chemin), "lancer", "--port",
                                      str(args.port)], cwd=RACINE, env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                http.client.HTTPConnection("127.0.0.1", args.port, timeout=1).connect()
                break
            except OSError:
                time.sleep(0.1)
        chauffe = [annonce(10**7 + i, alea) for i in range(args.echauffement)]
        envoyer(args.port, chauffe, args.debit)
        dernier = base.cx.execute("SELECT COALESCE(MAX(id), 0) FROM envois").fetchone()[0]
        liste = evenements(args.annonces, alea)
        sorties, debit = envoyer(args.port, liste, args.debit)
        for _ in range(60):
            if not base.cx.execute("SELECT COUNT(*) FROM envois WHERE etat IN ('pending', 'retry')").fetchone()[0]:
                break
            time.sleep(0.5)
        par_genre, attente = defaultdict(list), defaultdict(list)
        for genre, duree, total in sorties:
            if genre != "panne":
                par_genre[genre].append(duree)
                attente[genre].append(total)
        cx = base.cx
        livraisons = [x[0] for x in cx.execute(
            "SELECT CAST(ROUND((julianday(envoye_utc) - julianday(cree_utc)) * 86400e6) AS INTEGER) FROM envois"
            " WHERE etat = 'sent' AND id > ?", (dernier,))]
        rapport = {
            "commande": "python " + " ".join([str(Path(__file__).relative_to(RACINE)), *sys.argv[1:]]),
            "machine": machine(dossier.parent), "contenu": contenu, "echauffement": args.echauffement,
            "annonces_distinctes": args.annonces, "evenements": len(liste), "debit_demande": args.debit,
            "debit_reel": round(debit, 2), "pannes": Counter(x[2] for x in sorties if x[0] == "panne"),
            "reception_commit": {g: resumer(v) for g, v in sorted(par_genre.items())},
            "heure_prevue_reponse": {g: resumer(v) for g, v in sorted(attente.items())},
            "file_livraison": resumer(livraisons),
            "controle": {
                "alertes_en_double": cx.execute("SELECT COUNT(*) - COUNT(DISTINCT cle) FROM alertes").fetchone()[0],
                "envois": dict(cx.execute("SELECT etat, COUNT(*) FROM envois GROUP BY etat").fetchall()),
                "messages_recus": cx.execute("SELECT COUNT(*) FROM messages_simules").fetchone()[0],
                "alertes": cx.execute("SELECT COUNT(*) FROM alertes").fetchone()[0],
                "integrite": cx.execute("PRAGMA integrity_check").fetchone()[0]}}
        texte = json.dumps(rapport, ensure_ascii=False, indent=2)
        print(texte)
        if args.sortie:
            args.sortie.write_text(texte + "\n", encoding="utf-8")
        base.fermer()
    finally:
        if programme:
            programme.terminate()
            programme.wait(timeout=30)
        shutil.rmtree(dossier, ignore_errors=True)


if __name__ == "__main__":
    main()
