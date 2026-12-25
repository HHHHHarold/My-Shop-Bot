"""Messages Telegram qui expliquent ce qu'a donné une recherche."""
import html
from collections import Counter

from .claviers import NOUVELLE
from .collecte import VintedBloque
from .conversation import decrire
from .main import Bilan
from .requete import comprendre


def _liste(valeurs, maximum: int = 5) -> str:
    return ", ".join(html.escape(v) for v, _ in Counter(v for v in valeurs if v)
                     .most_common(maximum))


def _pluriel(n: int, mot: str = "annonce") -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def meilleures(b: Bilan, nombre: int | None = 3) -> list:
    """Celles dans ton budget, puis les plus avantageuses ; sans prix habituel connu,
    les moins chères."""
    maximum = b.recherche.prix_max or float("inf")
    return sorted(b.candidates, key=lambda x: (x[0].prix > maximum, x[1] is None,
                                               -x[1].score if x[1] else 0, x[0].prix))[:nombre]


def autre_taille(b: Bilan, montrees: int) -> str:
    """Conclusion affichée après « Autre taille »."""
    taille = html.escape(" ou ".join(b.recherche.tailles).replace(".", ","))
    texte = html.escape(comprendre(b.recherche.texte).texte)
    if b.erreur and not b.lues:
        return f"⚠️ {_raison(b.erreur)} Réessaie un peu plus tard."
    if montrees:
        trouvees = (f"J'en ai trouvé {len(b.candidates)}, voici les {montrees} plus avantageuses."
                    if len(b.candidates) > montrees else "C'est tout ce que j'ai trouvé.")
        return f"👆 « {texte} » en taille {taille}. {trouvees}"
    vues = _liste(a.taille for a in b.correspondent)
    return (f"🤷 Rien en taille {taille} pour « {texte} » en ce moment."
            + (f" Tailles vues : {vues}." if vues else ""))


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


def _suspectes(b: Bilan) -> str:
    return (f"🛡 {_pluriel(b.suspectes)} {'écartées' if b.suspectes > 1 else 'écartée'}, "
            "arnaque possible" if b.suspectes else "")


def premier_bilan(b: Bilan) -> str:
    """Réponse envoyée juste après la création d'une recherche."""
    r = b.recherche
    texte = html.escape(comprendre(r.texte).texte)
    if b.erreur and not b.lues:
        return (f"⚠️ Recherche n° {r.id} : {_raison(b.erreur)} "
                "Elle est bien enregistrée, je réessaie de temps en temps "
                "et je te préviens quand ça remarche.")
    if not b.correspondent:
        return (f"🤷 Recherche n° {r.id} : je n'ai trouvé aucune annonce récente pour "
                f"« {texte} ». Vérifie l'orthographe de la marque, ou mets moins de mots.\n"
                "Sinon je continue de surveiller.")
    total = _pluriel(len(b.correspondent))
    if not b.bonne_taille:
        return (f"🤷 Recherche n° {r.id} : {total} pour « {texte} », mais aucune en taille "
                f"{html.escape(' ou '.join(r.tailles))}. Tailles vues : "
                f"{_liste(a.taille for a in b.correspondent)}.\n"
                "Je te préviens dès qu'il y en a une.")
    if not b.candidates and b.suspectes:
        return (f"🤷 Recherche n° {r.id} : rien de fiable pour l'instant.\n{_suspectes(b)}.\n"
                "Je te préviens dès qu'il y en a une bonne.")
    if not b.candidates and b.ecartees:
        return (f"🤷 Recherche n° {r.id} : je n'ai trouvé que des annonces que tu as ignorées ou "
                "qui ressemblent à ce que tu ne veux plus voir.\n"
                "Je te préviens dès qu'il y en a une autre.")
    if not b.candidates:
        return (f"🤷 Recherche n° {r.id} : {_pluriel(len(b.bonne_taille))} à ta taille, mais "
                f"aucune en état « {html.escape(r.etat_min).lower()} » ou mieux. États vus : "
                f"{_liste(a.etat for a in b.bonne_taille).lower()}.\n"
                "Je te préviens dès qu'il y en a une.")

    choix = meilleures(b)
    alertes = b.envoyees + b.deja_envoyees
    if alertes:
        constat = f"{_pluriel(alertes, 'alerte')} dans cette conversation."
    elif r.prix_max:
        constat = f"Aucune sous ton prix maximum de {r.prix_max:.0f} € pour l'instant."
    else:
        constat = "Aucune n'est une vraie bonne affaire pour l'instant."
    titre = "La meilleure" if len(choix) == 1 else f"Les {len(choix)} meilleures"
    return "\n".join([
        f"🔎 Recherche n° {r.id} : {_pluriel(len(b.candidates))} à ta taille et dans l'état "
        f"voulu. {constat}", "", f"{titre} :", *(_ligne(a, ev) for a, ev in choix),
        *(["", _suspectes(b)] if b.suspectes else [])])


def bilan_general(bilans: list[Bilan], montrees: int = 0) -> str:
    """Réponse à « Vérifier maintenant » : une ligne par recherche."""
    if not bilans:
        return f"Aucune recherche pour l'instant. Touche « {NOUVELLE} » pour en créer une."
    if all(b.erreur and not b.lues for b in bilans):
        return alerte_panne(bilans[-1].erreur)
    texte = "✅ J'ai regardé Vinted."
    if montrees:
        texte += (" 👆 Voici la plus intéressante en ce moment." if montrees == 1 else
                  f" 👆 Voici les {montrees} plus intéressantes en ce moment.")
    for i, b in enumerate(bilans):
        if b.erreur and not b.lues:
            etat = "⚠️ Vinted ne répond pas"
        elif b.candidates:
            nouvelles = f", dont {_pluriel(b.envoyees, 'nouvelle')}" if b.envoyees else ""
            etat = f"{_pluriel(len(b.candidates))} pour toi{nouvelles}"
        else:
            etat = "rien à ta taille et dans l'état voulu pour l'instant"
        ligne = f"\n\n{decrire(b.recherche)}\n→ {etat}"
        if b.suspectes:
            ligne += f"\n{_suspectes(b)}"
        if len(texte) + len(ligne) > 3500:  # Telegram refuse au-delà de 4096 caractères
            return f"{texte}\n\n… et {len(bilans) - i} autres"
        texte += ligne
    return texte


def suite(b: Bilan, depart: int, montrees: int) -> str:
    """Conclusion affichée après « Voir les annonces »."""
    if b.erreur and not b.lues:
        return f"⚠️ {_raison(b.erreur)} Réessaie un peu plus tard."
    suspectes = f"\n{_suspectes(b)}" if b.suspectes else ""
    if not montrees:
        return ("C'est tout, il n'y en a pas d'autre pour l'instant." if depart else
                "🤷 Rien à te montrer pour l'instant. "
                "Je te préviens dès qu'il y en a une.") + suspectes
    reste = len(b.candidates) - depart - montrees
    return f"👆 {decrire(b.recherche)}\n" + (
        f"Il y en a encore {reste}." if reste > 0 else "C'est tout pour l'instant.") + suspectes
