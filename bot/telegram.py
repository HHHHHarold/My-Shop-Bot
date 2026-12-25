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


def formater(ev: Evaluation) -> str:
    a = ev.annonce
    e = html.escape
    lignes = [
        f'<a href="{e(a.url)}"><b>{e(a.titre)}</b></a>',
        " · ".join(x for x in (e(a.marque), f"taille {e(a.taille)}" if a.taille else "",
                               e(a.etat).lower()) if x),
        "",
        f"💶 <b>{a.prix:.0f} €</b> (≈ {ev.cout_total:.0f} € avec protection et port)",
    ]
    if ev.prix_marche:
        source = f", d'après {e(ev.reference)}" if ev.reference else ""
        lignes.append(f"📊 Prix habituel ≈ {ev.prix_marche:.0f} €{source}")
    else:
        lignes.append("📊 Prix habituel : pas assez d'annonces semblables pour le dire")
    if ev.vendeur:
        lignes.append(f"👤 Vendeur : {e(ev.vendeur)}")
    if ev.prudence:
        lignes.append(f"⚠️ Prudence : {e(', '.join(ev.prudence))}")
    if ev.raisons:
        lignes.append(f"👉 {e(', '.join(ev.raisons))}")
    return "\n".join(lignes)


def envoyer(token: str, chat_id: str, texte: str, photo: str = "",
            clavier: dict | None = None) -> bool:
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID manquant dans .env")
    base = f"https://api.telegram.org/bot{token}"
    # La légende d'une photo est limitée à 1024 caractères.
    if photo and len(texte) <= 1024:
        methode, donnees = "sendPhoto", {"chat_id": chat_id, "photo": photo,
                                         "caption": texte, "parse_mode": "HTML"}
    else:
        methode, donnees = "sendMessage", {"chat_id": chat_id, "text": texte,
                                           "parse_mode": "HTML"}
    if clavier:
        donnees["reply_markup"] = json.dumps(clavier)
    try:
        r = requests.post(f"{base}/{methode}", data=donnees, timeout=20)
    except Exception as e:
        # Le message d'erreur peut contenir l'URL, donc le jeton : on le masque.
        log.error("Telegram injoignable (%s) : %s", type(e).__name__,
                  str(e).replace(token, "***")[-200:])
        return False
    if r.status_code != 200:
        # On n'affiche pas l'URL, elle contient le jeton.
        log.error("Telegram a refusé le message (%s) : %s", r.status_code, r.text[:200].replace(token, "***"))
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
