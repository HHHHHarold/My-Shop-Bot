"""Le résumé du radar affiché par le bouton « Radar » de Telegram."""
import html
import json
from decimal import Decimal

from .config import PORT, charger
from .regles import argent
from .stockage import BaseRadar
from .texte import domaine_approuve


def resumer_radar(maximum: int = 3) -> str:
    config, e = charger(), html.escape
    base = BaseRadar(config.base)
    try:
        compte, lignes = base.compter(), []
        for a in base.annonces("ALERTE", maximum):
            contenu, d = json.loads(a["contenu"]), base.decisions(a["passage_id"])[0]
            titre = e(contenu["titre"])
            if domaine_approuve(contenu["url"], config.domaines):
                titre = f'<a href="{e(contenu["url"])}">{titre}</a>'
            fictive = "[fictive] " if a["type"] == "synthetique" else ""
            lignes.append(f"{fictive}{titre}\nCoût complet {argent(Decimal(d['cout']), d['devise'])}, marge "
                          f"prudente {argent(Decimal(d['marge']), d['devise'])}, confiance {d['confiance']}")
    finally:
        base.fermer()
    texte = (f"<b>Radar</b>\nAlertes : {compte['ALERTE']} · À vérifier : {compte['A_VERIFIER']} · "
             f"Rejets : {compte['REJET']}")
    if lignes:
        texte += "\n\n" + "\n\n".join(lignes)
    return (texte + "\n\nPour ajouter une annonce et voir chaque calcul, ouvre cette adresse sur "
            f"l'ordinateur où tourne le bot :\nhttp://127.0.0.1:{PORT}")
