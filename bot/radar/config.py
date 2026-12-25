"""Réglages du radar, lus dans le même .env que le bot."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from ..config import RACINE

PORT = 8321  # la même adresse est donnée par bot/conversation.py

# Correspondance exacte (avec ou sans « www. ») : un sous-domaine inconnu n'est pas approuvé.
DOMAINES_APPROUVES = frozenset(
    [f"vinted.{d}" for d in ("fr be lu nl de at it es pt pl cz sk hu ro lt se dk fi gr hr ie com "
                             "co.uk").split()]
    + ["ebay.fr", "ebay.ch", "ebay.de", "leboncoin.fr", "ricardo.ch", "anibis.ch", "catawiki.com",
       "drouot.com", "interencheres.com"])


class ErreurConfig(ValueError):
    pass


@dataclass(frozen=True)
class ConfigRadar:
    base: Path = RACINE / "radar.db"
    devise_reference: str = "EUR"
    rearmement_heures: int = 24
    domaines: frozenset = DOMAINES_APPROUVES
    telegram_actif: bool = False
    telegram_jeton: str = field(default="", repr=False)  # repr=False : jamais dans un journal
    telegram_destinataire: str = field(default="", repr=False)
    messages_par_minute: int = 20
    essais_max: int = 5

    @property
    def canal(self) -> str:
        return "telegram" if self.telegram_actif else "simulateur"


def base_par_defaut() -> Path:
    """À côté de vinted.db, dans un fichier à part : tes recherches actuelles ne risquent rien."""
    if chemin := os.getenv("RADAR_DB"):
        return RACINE / chemin
    bot = os.getenv("DB_PATH")
    return (RACINE / bot).with_name("radar.db") if bot else RACINE / "radar.db"


def charger(base: str | Path | None = None) -> ConfigRadar:
    load_dotenv(RACINE / ".env")

    def entier(nom: str, defaut: int, mini: int, maxi: int) -> int:
        brut = os.getenv(nom) or str(defaut)
        if not brut.isdecimal() or not mini <= int(brut) <= maxi:
            raise ErreurConfig(f"{nom} doit être un entier entre {mini} et {maxi}.")
        return int(brut)

    actif = os.getenv("RADAR_TELEGRAM", "non").strip().lower() in ("oui", "1", "true")
    jeton, destinataire = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
    if actif and not (jeton and destinataire):
        raise ErreurConfig("RADAR_TELEGRAM=oui, mais TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID est vide.")
    from .modeles import DEVISES
    devise = os.getenv("RADAR_DEVISE", "") or "EUR"
    if devise not in DEVISES:
        raise ErreurConfig(f"RADAR_DEVISE doit être l'une de ces devises : {', '.join(DEVISES)}.")
    return ConfigRadar(
        base=Path(base) if base else base_par_defaut(), devise_reference=devise,
        rearmement_heures=entier("RADAR_REARMEMENT_HEURES", 24, 0, 8760),
        telegram_actif=actif, telegram_jeton=jeton, telegram_destinataire=destinataire,
        messages_par_minute=entier("RADAR_MESSAGES_PAR_MINUTE", 20, 1, 60),
        essais_max=entier("RADAR_ESSAIS_MAX", 5, 1, 20))
