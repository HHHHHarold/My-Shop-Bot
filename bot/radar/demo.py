"""Démo hors ligne : une base à part, des données fictives, le simulateur pour canal."""
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from ..config import RACINE
from .config import ConfigRadar
from .importation import importer
from .mesures import Mesures
from .modeles import LIBELLES, Profil, Taux, aujourd_hui, valider
from .notification import Facteur
from .pipeline import ENVOIS, Pipeline
from .regles import argent, nombre
from .stockage import BaseRadar

JEU = Path(__file__).parent / "jeu_synthetique" / "v1"
BASE_DEMO = RACINE / "radar-demo.db"
A_MONTRER = ("S-001", "S-002", "S-003", "S-004")
NOMS = {"ALERTE": "ALERTE", "A_VERIFIER": "À VÉRIFIER", "REJET": "REJET"}


def config_demo(config: ConfigRadar, base: Path = BASE_DEMO) -> ConfigRadar:
    return replace(config, base=base, telegram_actif=False, telegram_jeton="", telegram_destinataire="")


def ajouter_exemples(base: BaseRadar, actifs: bool = False):
    """Les profils d'exemple, inactifs sauf dans la démo. Un profil déjà modifié n'est pas touché."""
    connus = {p["profil"].nom for p in base.profils()}
    for brut in json.loads((JEU / "profils.json").read_text(encoding="utf-8")):
        if brut["nom"] not in connus:
            pid = base.garder_profil(valider(Profil, brut), exemple=True)
            if actifs:
                base.activer_profil(pid, True)


def charger(base: BaseRadar, config: ConfigRadar) -> list:
    pipeline, mesures = Pipeline(base, config), Mesures(base)
    ajouter_exemples(base, actifs=True)
    base.garder_taux(valider(Taux, {"de": "CHF", "vers": "EUR", "taux": "1.05", "date": aujourd_hui(),
                                    "source": "fictif, pour la démonstration"}))
    return [importer(pipeline, genre, (JEU / f"{genre}.csv").read_bytes(), f"{genre}.csv", mesures=mesures)
            for genre in ("comparables", "annonces")]


def expliquer(base: BaseRadar, aid: int) -> str:
    """La décision en texte, la même que sur la page locale."""
    a = base.annonce(aid)
    d = base.decisions(a["passage_id"])[0]
    det, devise = d["detail"], d["devise"] or "EUR"

    def somme(x):
        return argent(Decimal(x), devise)
    lignes = [f"{NOMS[a['verdict']]}  {a['titre']}"]
    if d["profil_id"]:
        lignes.append(f"  Profil : {d['profil_id']} (version {d['profil_version']})")
    lignes += [f"  - {m['texte']}" for m in d["motifs"]]
    if det["couts"]:
        lignes.append("  Coût : " + " + ".join(
            f"{LIBELLES[x['poste']].lower()} {somme(x['montant']) if x['montant'] is not None else 'inconnu'}"
            for x in det["couts"] if x["statut"] not in ("non_applicable", "inclus")))
    if d["cout"] is not None:
        lignes.append(f"  Coût complet : {somme(d['cout'])}")
    if c := det["cote"]:
        if c["n"]:
            lignes.append(f"  Cote : {c['n']} ventes ({c['base']}), médiane {somme(c['mediane'])}, "
                          f"P25 {somme(c['p25'])}, P75 {somme(c['p75'])}, confiance {d['confiance']}")
        lignes.append(f"  Comparables écartés : {c['exclus_total']}")
    if det["net"] is not None:
        lignes.append(f"  Revente nette prudente : {somme(det['net'])}")
    if d["marge"] is not None:
        rendement = det["rendement_pct"]
        lignes.append(f"  Marge prudente : {somme(d['marge'])}"
                      + (f" ({nombre(Decimal(rendement), 1)} %)" if rendement is not None else ""))
    passage = base.cx.execute("SELECT envoi FROM passages WHERE id = ?", (a["passage_id"],)).fetchone()
    lignes.append(f"  Envoi : {ENVOIS[passage['envoi']]}")
    return "\n".join(lignes)


def lancer(config: ConfigRadar, chemin: Path = BASE_DEMO) -> BaseRadar:
    """Charge le jeu fictif, vide la file dans le simulateur et montre quatre décisions."""
    config = config_demo(config, chemin)
    base = BaseRadar(config.base)
    ventes, annonces = charger(base, config)
    remis = Facteur(base, config).vider()
    print("DÉMO : données entièrement fictives, aucun accès à internet.\n")
    print(f"{ventes.total} ventes et {annonces.total} annonces lues, {remis} alertes remises au simulateur.\n")
    for numero in A_MONTRER:
        aid = base.cx.execute("SELECT annonce_id FROM identites WHERE cle = ?",
                              (f"id:demo:{numero}",)).fetchone()[0]
        print(expliquer(base, aid), "\n")
    print("Messages reçus par le simulateur :\n")
    for m in base.cx.execute("SELECT texte FROM messages_simules ORDER BY recu_utc, cle"):
        print("  | " + m["texte"].replace("\n", "\n  | "), "\n")
    return base
