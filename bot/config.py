"""Lecture de config.yaml et des variables d'environnement (.env)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

RACINE = Path(__file__).resolve().parent.parent


@dataclass
class Recherche:
    """Une recherche précise : « Barbour Beaufort », taille 50, 80 € max."""
    texte: str
    tailles: list[str] = field(default_factory=list)
    prix_max: float | None = None
    etat_min: str = ""
    id: int | None = None
    filtres: dict = field(default_factory=dict)  # appris avec « Ignorer » : mots, plafond


@dataclass
class Config:
    reglages: dict
    etats_bonus: dict
    recherches: list[Recherche]
    telegram_token: str
    telegram_chat_id: str
    domaine: str
    db_path: str
    site_url: str = ""  # site « Ma Veille », facultatif
    cle_bot: str = ""


def charger(chemin: str | Path = RACINE / "config.yaml") -> Config:
    load_dotenv(RACINE / ".env")
    with open(chemin, encoding="utf-8") as f:
        brut = yaml.safe_load(f)

    recherches = []
    for contenu in (brut.get("profils") or {}).values():
        for r in contenu.get("recherches") or []:
            recherches.append(Recherche(
                texte=r["texte"],
                tailles=[str(t) for t in r.get("tailles") or []],
                prix_max=r.get("prix_max"),
                etat_min=r.get("etat_min", ""),
            ))

    return Config(
        reglages=brut.get("reglages") or {},
        etats_bonus=brut.get("etats_bonus") or {},
        recherches=recherches,
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        domaine=os.getenv("VINTED_DOMAIN", "www.vinted.fr"),
        db_path=os.getenv("DB_PATH", str(RACINE / "vinted.db")),
        site_url=os.getenv("SITE_URL", "").strip(),
        cle_bot=os.getenv("CLE_BOT", "").strip(),
    )
