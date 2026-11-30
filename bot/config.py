"""Lecture de config.yaml et des variables d'environnement (.env)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

RACINE = Path(__file__).resolve().parent.parent


@dataclass
class Recherche:
    profil: str
    marque: str
    tailles: list[str] = field(default_factory=list)
    categorie: str = ""
    mots: str = ""

    @property
    def texte(self) -> str:
        return " ".join(x for x in (self.marque, self.mots, self.categorie) if x)


@dataclass
class Config:
    reglages: dict
    etats_bonus: dict
    recherches: list[Recherche]
    telegram_token: str
    telegram_chat_id: str
    domaine: str
    db_path: str


def charger(chemin: str | Path = RACINE / "config.yaml") -> Config:
    load_dotenv(RACINE / ".env")
    with open(chemin, encoding="utf-8") as f:
        brut = yaml.safe_load(f)

    recherches = []
    for profil, contenu in (brut.get("profils") or {}).items():
        for r in contenu.get("recherches") or []:
            recherches.append(Recherche(
                profil=profil,
                marque=r["marque"],
                tailles=[str(t) for t in r.get("tailles") or []],
                categorie=r.get("categorie", ""),
                mots=r.get("mots", ""),
            ))

    return Config(
        reglages=brut.get("reglages") or {},
        etats_bonus=brut.get("etats_bonus") or {},
        recherches=recherches,
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        domaine=os.getenv("VINTED_DOMAIN", "www.vinted.fr"),
        db_path=os.getenv("DB_PATH", str(RACINE / "vinted.db")),
    )
