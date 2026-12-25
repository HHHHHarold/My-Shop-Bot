"""Messages Telegram qui expliquent ce qu'a donné une recherche."""
import html
from collections import Counter

from .claviers import NOUVELLE
from .collecte import VintedBloque
from .conversation import decrire
from .main import Bilan
from .requete import comprendre
from .scoring import a_signaler


def _liste(valeurs, maximum: int = 5) -> str:
    return ", ".join(html.escape(v) for v, _ in Counter(v for v in valeurs if v)
                     .most_common(maximum))


def _pluriel(n: int, mot: str = "annonce") -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def affaires(b: Bilan) -> list:
    """Les vraies bonnes affaires, les plus avantageuses d'abord."""
    return sorted((x for x in b.candidates if a_signaler(x[1], b.recherche.prix_max)),
                  key=lambda x: -x[1].score)


def autres(b: Bilan) -> list:
    """Le reste, à ta taille : dans ton budget d'abord, puis du moins cher au plus cher par
    rapport au prix habituel ; les prix habituels inconnus à la fin."""
    maximum = b.recherche.prix_max or float("inf")
    return sorted((x for x in b.candidates if not a_signaler(x[1], b.recherche.prix_max)),
                  key=lambda x: (x[0].prix > maximum, x[1] is None,
                                 -x[1].remise if x[1] else 0, x[0].prix))


def toutes(b: Bilan) -> list:
    return affaires(b) + autres(b)


def compte_affaires(n: int) -> str:
    return f"{n} bonne{'s' if n > 1 else ''} affaire{'s' if n > 1 else ''}"


def autre_taille(b: Bilan, montrees: int) -> str:
    """Conclusion affichée après « Autre taille »."""
    taille = html.escape(" ou ".join(b.recherche.tailles).replace(".", ","))
    texte = html.escape(comprendre(b.recherche.texte).texte)
    if b.erreur and not b.lues:
        return f"{_raison(b.erreur)} Réessaie un peu plus tard."
    if montrees:
        n = len(b.candidates)
        trouvees = (f"J'en ai trouvé {n}, les {montrees} plus avantageuses sont au-dessus."
                    if n > montrees else "C'est tout ce que j'ai trouvé.")
        return f"« {texte} » en taille {taille}. {trouvees}"
    vues = _liste(a.taille for a in b.correspondent)
    return (f"Rien en taille {taille} pour « {texte} » en ce moment."
            + (f" Tailles vues : {vues}." if vues else ""))


def _raison(erreur) -> str:
    if isinstance(erreur, VintedBloque):
        return ("Vinted bloque mon serveur (protection anti-robots). "
                "Ce n'est pas ta recherche qui est en cause.")
    return "Vinted ne me répond pas pour le moment."


def alerte_panne(erreur) -> str:
    return (f"{_raison(erreur)} Je ne peux donc rien te proposer pour l'instant. "
            "Je réessaie de temps en temps et je te préviens quand ça remarche.")


def _suspectes(b: Bilan) -> str:
    return (f"{_pluriel(b.suspectes)} {'écartées' if b.suspectes > 1 else 'écartée'}, "
            "arnaque possible" if b.suspectes else "")


def premier_bilan(b: Bilan) -> str:
    """Réponse envoyée juste après la création d'une recherche."""
    r = b.recherche
    texte = html.escape(comprendre(r.texte).texte)
    if b.erreur and not b.lues:
        return (f"Recherche n° {r.id} : {_raison(b.erreur)} "
                "Elle est bien enregistrée, je réessaie de temps en temps "
                "et je te préviens quand ça remarche.")
    if not b.correspondent:
        return (f"Recherche n° {r.id} : je n'ai trouvé aucune annonce récente pour "
                f"« {texte} ». Vérifie l'orthographe de la marque, ou mets moins de mots.\n"
                "Sinon je continue de surveiller.")
    total = _pluriel(len(b.correspondent))
    if not b.bonne_taille:
        return (f"Recherche n° {r.id} : {total} pour « {texte} », mais aucune en taille "
                f"{html.escape(' ou '.join(r.tailles))}. Tailles vues : "
                f"{_liste(a.taille for a in b.correspondent)}.\n"
                "Je te préviens dès qu'il y en a une.")
    if not b.candidates and b.suspectes:
        return (f"Recherche n° {r.id} : rien de fiable pour l'instant.\n{_suspectes(b)}.\n"
                "Je te préviens dès qu'il y en a une bonne.")
    if not b.candidates and b.ecartees:
        return (f"Recherche n° {r.id} : je n'ai trouvé que des annonces que tu as ignorées ou "
                "qui ressemblent à ce que tu ne veux plus voir.\n"
                "Je te préviens dès qu'il y en a une autre.")
    if not b.candidates:
        return (f"Recherche n° {r.id} : {_pluriel(len(b.bonne_taille))} à ta taille, mais "
                f"aucune en état « {html.escape(r.etat_min).lower()} » ou mieux. États vus : "
                f"{_liste(a.etat for a in b.bonne_taille).lower()}.\n"
                "Je te préviens dès qu'il y en a une.")

    alertes = b.envoyees + b.deja_envoyees
    total = f"{_pluriel(len(b.candidates))} à ta taille et dans l'état voulu"
    if alertes:
        constat = (f"{total}, dont {compte_affaires(alertes)} que je t'ai "
                   f"envoyée{'s' if alertes > 1 else ''}.")
    else:
        constat = (f"{total}, mais aucune bonne affaire pour l'instant"
                   + (f" sous {r.prix_max:.0f} €." if r.prix_max else "."))
    inconnus = sum(ev is None for _, ev in b.candidates)
    return "\n".join([
        f"Recherche n° {r.id} : {constat}",
        *([f"Prix habituel inconnu pour {_pluriel(inconnus)}, faute d'articles semblables."]
          if inconnus else []),
        *([f"{_suspectes(b)}."] if b.suspectes else []),
        "Je te préviens dès qu'une bonne affaire arrive."])


def bilan_general(bilans: list[Bilan], montrees: int = 0) -> str:
    """Réponse à « Vérifier maintenant » : une ligne par recherche."""
    if not bilans:
        return f"Aucune recherche pour l'instant. Touche « {NOUVELLE} » pour en créer une."
    if all(b.erreur and not b.lues for b in bilans):
        return alerte_panne(bilans[-1].erreur)
    if montrees:
        texte = ("La meilleure affaire du moment est juste au-dessus." if montrees == 1 else
                 f"Les {montrees} meilleures affaires du moment sont juste au-dessus.")
    else:
        texte = "J'ai regardé Vinted : aucune bonne affaire en ce moment."
    for i, b in enumerate(bilans):
        if b.erreur and not b.lues:
            etat = "Vinted ne répond pas"
        elif b.candidates:
            n = len(affaires(b))
            etat = (f"{compte_affaires(n) if n else 'aucune bonne affaire'} sur "
                    f"{_pluriel(len(b.candidates))} à ta taille")
        else:
            etat = "rien à ta taille et dans l'état voulu pour l'instant"
        ligne = f"\n\n{decrire(b.recherche)}\n→ {etat}"
        if b.suspectes:
            ligne += f"\n{_suspectes(b)}"
        if len(texte) + len(ligne) > 3500:  # Telegram refuse au-delà de 4096 caractères
            return f"{texte}\n\n… et {len(bilans) - i} autres"
        texte += ligne
    return texte


def suite(b: Bilan, liste: list, depart: int, montrees: int, voir_autres: bool) -> str:
    """Conclusion affichée après « Voir les bonnes affaires » ou « Voir les autres »."""
    if b.erreur and not b.lues:
        return f"{_raison(b.erreur)} Réessaie un peu plus tard."
    nom = "annonce" if voir_autres else "bonne affaire"
    reste = len(liste) - depart - montrees
    if reste > 0 and montrees:
        fin = f"Il en reste {reste}."
    elif depart or montrees:
        fin = "C'est tout pour l'instant."
    else:
        fin = f"Aucune {nom} pour l'instant. Je te préviens dès qu'une bonne affaire arrive."
    lignes = [decrire(b.recherche), fin]
    if voir_autres and montrees:
        lignes.insert(1, "Ces annonces sont à ta taille, mais ce ne sont pas de bonnes affaires.")
    if b.suspectes:
        lignes.append(f"{_suspectes(b)}.")
    return "\n".join(lignes)
