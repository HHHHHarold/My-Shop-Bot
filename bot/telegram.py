"""Envoi des alertes sur Telegram via l'API Bot (sendPhoto / sendMessage)."""
import html
import json
import logging

import requests
import truststore

# Utilise le magasin de certificats de Windows (ou macOS) plutôt qu'un fichier
# de certificats embarqué : c'est ce qui permet de passer quand un antivirus ou
# un réseau d'entreprise inspecte le HTTPS avec sa propre autorité reconnue par
# le système. La vérification des certificats reste active.
truststore.inject_into_ssl()

from .scoring import Evaluation

log = logging.getLogger(__name__)


def _prix(ev: Evaluation) -> list[str]:
    prix = f"<b>{ev.annonce.prix:.0f} €</b>"
    if not ev.prix_marche:
        return [prix, "Prix habituel inconnu : pas assez d'annonces semblables."]
    ecart = round(ev.remise * 100)
    if ecart >= 5:
        prix += f", soit {ecart} % de moins que d'habitude"
    elif ecart <= -5:
        prix += f", soit {-ecart} % de plus que d'habitude"
    else:
        prix += ", le prix habituel"
    source = f" ({ev.nombre} annonces de {html.escape(ev.reference)})" if ev.reference else ""
    return [prix, f"Prix habituel : {ev.prix_marche:.0f} €{source}"]


def formater(ev: Evaluation, prix_max: float | None = None) -> str:
    a = ev.annonce
    e = html.escape
    lignes = [
        f'<a href="{e(a.url)}"><b>{e(a.titre)}</b></a>',
        " · ".join(x for x in (e(a.marque), f"taille {e(a.taille)}" if a.taille else "",
                               e(a.etat).lower()) if x),
        "",
        *_prix(ev),
    ]
    if prix_max and a.prix > prix_max:
        lignes.append(f"Au-dessus de ton maximum de {prix_max:.0f} €.")
    elif ev.revente:
        lignes.append(f"Revente possible, environ {ev.marge_revente:.0f} € de marge.")
    if ev.vendeur or ev.prudence:
        lignes.append("")
    if ev.vendeur:
        lignes.append(f"Vendeur : {e(ev.vendeur)}")
    if ev.prudence:
        lignes.append(f"Attention : {e(', '.join(ev.prudence))}.")
    return "\n".join(lignes)


def envoyer(token: str, chat_id: str, texte: str, photo: str | bytes = "",
            clavier: dict | None = None) -> bool:
    """photo : une adresse, ou directement le contenu d'une image."""
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant dans .env")
    donnees, fichiers, methode = {"chat_id": chat_id, "parse_mode": "HTML"}, None, "sendMessage"
    # La légende d'une photo est limitée à 1024 caractères.
    if photo and len(texte) <= 1024:
        methode, donnees["caption"] = "sendPhoto", texte
        if isinstance(photo, bytes):
            fichiers = {"photo": ("photos.jpg", photo, "image/jpeg")}
        else:
            donnees["photo"] = photo
    else:
        donnees["text"] = texte
    if clavier:
        donnees["reply_markup"] = json.dumps(clavier)
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{methode}", data=donnees,
                          files=fichiers, timeout=30)
    except Exception as e:
        # Le message d'erreur peut contenir l'URL, donc le jeton : on le masque.
        log.error("Telegram injoignable (%s) : %s", type(e).__name__,
                  str(e).replace(token, "***")[-200:])
        return False
    if r.status_code != 200:
        # On n'affiche pas l'URL, elle contient le jeton.
        log.error("Telegram a refusé le message (%s) : %s", r.status_code,
                  r.text[:200].replace(token, "***"))
        return False
    return True


def appeler(token: str, methode: str, delai: int = 20, **donnees) -> dict | None:
    """Appel générique à l'API Bot. Renvoie le champ « result » ou None."""
    donnees = {k: v for k, v in donnees.items() if v is not None}
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{methode}",
                          json=donnees, timeout=delai + 10)
        rep = r.json()
    except Exception as e:
        log.error("Telegram injoignable (%s) : %s", type(e).__name__,
                  str(e).replace(token, "***")[-200:])
        return None
    if not rep.get("ok"):
        if "message is not modified" in rep.get("description", ""):
            return {}  # double appui sur un bouton : l'écran est déjà à jour
        log.error("Telegram %s refusé : %s", methode, str(rep)[:200].replace(token, "***"))
        return None
    return rep.get("result")


def envoyer_suivi(token: str, chat_id: str, texte: str, clavier: dict | None = None
                  ) -> tuple[str, str, int]:
    """Envoi en texte simple dont on veut connaître le sort exact, pour la file du radar.

    Renvoie (état, détail, secondes à attendre). « ambigu » : le message est peut-être arrivé."""
    donnees = {"chat_id": chat_id, "text": texte[:4096], "link_preview_options": {"is_disabled": True}}
    if clavier:
        donnees["reply_markup"] = clavier
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json=donnees, timeout=20)
    except (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError) as e:
        return "reessayer", type(e).__name__, 0
    except requests.exceptions.ConnectionError as e:
        # Connexion jamais établie : rien n'est parti. Coupure ensuite : on ne sait pas.
        jamais = any(x in repr(e) for x in ("NewConnectionError", "NameResolutionError"))
        return ("reessayer" if jamais else "ambigu"), type(e).__name__, 0
    except requests.exceptions.RequestException as e:
        return "ambigu", type(e).__name__, 0
    try:
        rep = r.json()
    except ValueError:
        rep = {}
    if not isinstance(rep, dict):
        rep = {}
    if r.status_code == 200 and rep.get("ok") is True:
        return "ok", "", 0
    if r.status_code == 429:
        attendre = (rep.get("parameters") or {}).get("retry_after", 30)
        return "reessayer", "Telegram demande de ralentir", min(int(attendre), 3600)
    if 400 <= r.status_code < 500:
        return "refus", f"Refus de Telegram ({r.status_code})", 0
    return "ambigu", f"Réponse {r.status_code} de Telegram", 0
