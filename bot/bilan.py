"""Messages Telegram qui expliquent ce qu'a donné une recherche."""
import html
from collections import Counter

from .collecte import VintedBloque
from .conversation import decrire
from .main import Bilan
from .requete import comprendre


def _liste(valeurs, maximum: int = 5) -> str:
    return ", ".join(html.escape(v) for v, _ in Counter(v for v in valeurs if v)
                     .most_common(maximum))


def _pluriel(n: int, mot: str = "annonce") -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def _ligne(annonce, ev) -> str:
    marche = f" (prix habituel ≈ {ev.prix_marche:.0f} €)" if ev else ""
    return (f'• <a href="{html.escape(annonce.url)}">{html.escape(annonce.titre)}</a>\n'
            f"   <b>{annonce.prix:.0f} €</b>{marche} · {html.escape(annonce.taille)} · "
            f"{html.escape(annonce.etat).lower()}")


def _raison(erreur) -> str:
    if isinstance(erreur, VintedBloque):
        return ("Vinted bloque mon serveur (protection anti-robots). "
                "Ce n'est pas ta recherche qui est en cause.")
    return "Vinted ne me répond pas pour le moment."


def alerte_panne(erreur) -> str:
    return (f"⚠️ {_raison(erreur)} Je ne peux donc rien te proposer pour l'instant. "
            "Je réessaie de temps en temps et je te préviens quand ça remarche.")


def premier_bilan(b: Bilan) -> str:
    """Réponse envoyée juste après la création d'une recherche."""
    r = b.recherche
    texte = html.escape(comprendre(r.texte).texte)
    if b.erreur and not b.lues:
        return (f"⚠️ Recherche n° {r.id} : {_raison(b.erreur)} "
                "Elle est bien enregistrée, je réessaie de temps en temps "
                "et je te préviens quand ça remarche.")
    corriger = f"Pour la refaire : /stop {r.id} puis /cherche."
    if not b.correspondent:
        return (f"🤷 Recherche n° {r.id} : je n'ai trouvé aucune annonce récente pour "
                f"« {texte} ». Vérifie l'orthographe de la marque, ou mets moins de mots. "
                f"{corriger}\nSinon je continue de surveiller.")
    total = _pluriel(len(b.correspondent))
    if not b.bonne_taille:
        return (f"🤷 Recherche n° {r.id} : {total} pour « {texte} », mais aucune en taille "
                f"{html.escape(' ou '.join(r.tailles))}. Tailles vues : "
                f"{_liste(a.taille for a in b.correspondent)}.\n"
                f"Je te préviens dès qu'il y en a une. {corriger}")
    if not b.candidates:
        return (f"🤷 Recherche n° {r.id} : {_pluriel(len(b.bonne_taille))} à ta taille, mais "
                f"aucune en état « {html.escape(r.etat_min).lower()} » ou mieux. États vus : "
                f"{_liste(a.etat for a in b.bonne_taille).lower()}.\n"
                f"Je te préviens dès qu'il y en a une. {corriger}")

    # Les plus avantageuses d'abord ; sans prix habituel connu, les moins chères ensuite.
    meilleures = sorted(b.candidates,
                        key=lambda x: (x[1] is None, -x[1].score if x[1] else 0, x[0].prix))[:3]
    alertes = b.envoyees + b.deja_envoyees
    if alertes:
        constat = f"{_pluriel(alertes, 'alerte')} dans cette conversation."
    elif r.prix_max:
        constat = f"Aucune sous ton prix maximum de {r.prix_max:.0f} € pour l'instant."
    else:
        constat = "Aucune n'est une vraie bonne affaire pour l'instant."
    titre = "La meilleure" if len(meilleures) == 1 else f"Les {len(meilleures)} meilleures"
    return "\n".join([
        f"🔎 Recherche n° {r.id} : {_pluriel(len(b.candidates))} à ta taille et dans l'état "
        f"voulu. {constat}", "", f"{titre} :", *(_ligne(a, ev) for a, ev in meilleures)])


def bilan_general(bilans: list[Bilan]) -> str:
    """Réponse à /maintenant : une ligne par recherche."""
    if not bilans:
        return "Aucune recherche pour l'instant. Envoie /cherche pour en créer une."
    if all(b.erreur and not b.lues for b in bilans):
        return alerte_panne(bilans[-1].erreur)
    lignes = ["✅ Vérification terminée :"]
    for b in bilans:
        if b.erreur and not b.lues:
            etat = "⚠️ Vinted ne répond pas"
        else:
            etat = (f"{_pluriel(len(b.correspondent))}, dont {len(b.candidates)} à ta taille "
                    f"et dans l'état voulu, {_pluriel(b.envoyees, 'nouvelle')} "
                    f"alerte{'s' if b.envoyees > 1 else ''}")
        numero = f"{b.recherche.id} · " if b.recherche.id else ""
        lignes.append(f"{numero}{decrire(b.recherche)}\n   → {etat}")
    texte = lignes[0]
    for i, ligne in enumerate(lignes[1:], 1):
        if len(texte) + len(ligne) > 3500:  # Telegram refuse au-delà de 4096 caractères
            return f"{texte}\n… et {len(lignes) - i} autres"
        texte += "\n" + ligne
    return texte
