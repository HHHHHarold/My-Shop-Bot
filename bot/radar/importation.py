"""Lecture de fichiers CSV et JSONL autorisés. Une ligne invalide est signalée, pas bloquante."""
import csv
import io
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .modeles import (POSTES_ENTREE, Annonce, Comparable, ErreurValidation, Statut, Taux, TypeDonnee,
                      valider)
from .pipeline import Pipeline
from .stockage import iso, maintenant
from .texte import id_vinted, normaliser

TAILLE_MAX = 10 * 1024 * 1024
LIGNES_MAX = 50_000
LIGNE_MAX = 64 * 1024
MONTANTS = ("prix", *POSTES_ENTREE)
SUFFIXES = ("statut", "origine", "nature", "date_bareme")
GENRES = {"annonces": Annonce, "comparables": Comparable, "taux": Taux}


def _colonnes(classe) -> set[str]:
    noms = set(classe.model_fields)
    if classe is Annonce:
        noms |= {f"{m}_{s}" for m in MONTANTS for s in SUFFIXES}
    return noms


COLONNES = {genre: _colonnes(classe) for genre, classe in GENRES.items()}


@dataclass
class Rapport:
    genre: str
    fichier: str
    historique: bool = False
    total: int = 0
    acceptees: int = 0
    doublons: int = 0
    erreurs: list[tuple[int, str]] = field(default_factory=list)
    avertissement: str = ""
    verdicts: dict = field(default_factory=dict)
    id: int | None = None


def montant(brut: dict, nom: str) -> dict:
    """« 5 », « inclus », « non applicable » ou vide -> un montant et son statut."""
    v = brut.get(nom)
    if isinstance(v, dict):
        return v
    m = {s: brut[f"{nom}_{s}"] for s in SUFFIXES if brut.get(f"{nom}_{s}") not in (None, "")}
    texte = normaliser(v) if isinstance(v, str) else None
    if texte in ("na", "n a", "non applicable", "inclus", "deja inclus"):
        return {"statut": texte, **m}
    if v is None or (texte == "" and not str(v).strip()) or texte == "inconnu":
        return m
    return {"montant": v, "statut": Statut.CONNU, **m}


def _date_relative(v, jour_seul: bool):
    """« J-12 » ou « H-3 », réservé aux données fictives : le jeu de démo ne vieillit pas."""
    m = re.fullmatch(r"([JH])-(\d{1,4})", v.strip()) if isinstance(v, str) else None
    if not m:
        return v
    quand = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    quand -= timedelta(days=int(m[2])) if m[1] == "J" else timedelta(hours=int(m[2]))
    return quand.date().isoformat() if jour_seul else quand.isoformat()


def preparer_annonce(brut: dict, type_defaut: TypeDonnee) -> dict:
    """Champs à plat (formulaire, CSV) ou imbriqués (JSONL) -> données d'une Annonce."""
    d = {k: v for k, v in brut.items() if k in Annonce.model_fields and k not in MONTANTS}
    fictive = normaliser(str(brut.get("type") or "")) == TypeDonnee.SYNTHETIQUE
    d["type"] = TypeDonnee.SYNTHETIQUE if fictive else type_defaut
    d |= {m: montant(brut, m) for m in MONTANTS}
    url = d.get("url")
    if isinstance(url, str) and url.strip():
        try:
            numero = id_vinted(url.strip())
        except ValueError:
            numero = None  # le motif exact viendra de la validation
        if numero:
            d["source"] = d.get("source") or "vinted"
            if d["source"] == "vinted":
                d["id_source"] = d.get("id_source") or numero
    d["source"] = d.get("source") or "saisie"
    publiee = d.get("date_publication")
    if fictive:
        publiee = _date_relative(publiee, jour_seul=False)
    if publiee in (None, ""):
        d["date_publication"], d["date_publication_fiable"] = None, False
    else:
        jour_seul = isinstance(publiee, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", publiee.strip())
        d["date_publication"] = f"{publiee.strip()}T00:00:00+00:00" if jour_seul else publiee
        dit = normaliser(str(brut.get("date_publication_fiable") or "oui"))
        d["date_publication_fiable"] = not jour_seul and dit in ("oui", "true", "1")
    return d


def preparer_comparable(brut: dict, type_defaut: TypeDonnee) -> dict:
    d = {k: v for k, v in brut.items() if k in Comparable.model_fields}
    fictive = normaliser(str(brut.get("type") or "")) == TypeDonnee.SYNTHETIQUE
    d["type"] = TypeDonnee.SYNTHETIQUE if fictive else type_defaut
    if fictive:
        d["date"] = _date_relative(d.get("date"), jour_seul=True)
    if isinstance(d.get("date"), str):
        d["date"] = d["date"].strip()
    return d


def _decoder(ligne: bytes) -> str:
    if len(ligne) > LIGNE_MAX:
        raise ErreurValidation(["ligne trop longue"])
    try:
        return ligne.decode("utf-8")
    except UnicodeDecodeError:
        raise ErreurValidation(["texte illisible : enregistre le fichier en UTF-8"]) from None


def _refuser(x):
    raise ValueError(x)


def lire_jsonl(contenu: bytes):
    for numero, ligne in enumerate(contenu.removeprefix(b"\xef\xbb\xbf").split(b"\n"), 1):
        if not ligne.strip():
            continue
        try:
            objet = json.loads(_decoder(ligne), parse_float=Decimal, parse_constant=_refuser)
            if not isinstance(objet, dict):
                raise ValueError
            yield numero, objet
        except ErreurValidation as e:
            yield numero, e
        except (ValueError, RecursionError):
            yield numero, ErreurValidation(["JSON invalide"])


def lire_csv(contenu: bytes):
    # Un octet illisible ne condamne que sa ligne : il est repéré plus loin, champ par champ.
    texte = contenu.removeprefix(b"\xef\xbb\xbf").decode("utf-8", errors="surrogateescape")
    premiere = texte.split("\n", 1)[0]
    separateur = max(";,\t", key=premiere.count)
    csv.field_size_limit(LIGNE_MAX)
    lecteur = csv.reader(io.StringIO(texte, newline=""), delimiter=separateur)
    entetes, precedente = None, 0
    while True:
        try:
            ligne = next(lecteur)
        except StopIteration:
            return
        except csv.Error:
            yield precedente + 1, ErreurValidation(["ligne CSV illisible (guillemets ou champ trop long)"])
            precedente = lecteur.line_num
            continue
        numero, precedente = precedente + 1, lecteur.line_num
        if not any(x.strip() for x in ligne):
            continue
        if entetes is None:
            entetes = [normaliser(x).replace(" ", "_") for x in ligne]
            if len(set(entetes)) != len(entetes):
                raise ErreurValidation(["deux colonnes portent le même nom"])
            continue
        if len(ligne) != len(entetes):
            yield numero, ErreurValidation([f"{len(ligne)} colonnes au lieu de {len(entetes)}"])
        else:
            yield numero, dict(zip(entetes, ligne))


def importer(pipeline: Pipeline, genre: str, contenu: bytes, fichier: str, *, historique: bool = False,
             mesures=None) -> Rapport:
    """Importe tout le fichier et garde le rapport en base. Chaque ligne a sa propre transaction."""
    if genre not in GENRES:
        raise ErreurValidation(["genre d'import inconnu"])
    if len(contenu) > TAILLE_MAX:
        raise ErreurValidation([f"fichier trop gros (maximum {TAILLE_MAX // 1024 // 1024} Mo)"])
    rapport = Rapport(genre, fichier[-120:], historique)
    ignorees: set[str] = set()
    base = pipeline.base
    lignes = lire_jsonl(contenu) if fichier.lower().endswith((".jsonl", ".ndjson")) else lire_csv(contenu)
    while True:
        try:
            numero, brut = next(lignes)
        except StopIteration:
            break
        debut = time.perf_counter_ns()
        if rapport.total >= LIGNES_MAX:
            rapport.avertissement = f"Arrêt après {LIGNES_MAX} lignes : découpe le fichier. "
            break
        rapport.total += 1
        try:
            if isinstance(brut, ErreurValidation):
                raise brut
            # Vendeur, identifiant de compte, cookies : tout ce qui est hors contrat est oublié ici.
            ignorees |= {str(k)[:40] for k in brut.keys() - COLONNES[genre]}
            if genre == "annonces":
                r = pipeline.recevoir(preparer_annonce(brut, TypeDonnee.IMPORT), historique=historique,
                                      debut_ns=debut)
                nouvelle, famille = not r.doublon, r.genre
                rapport.verdicts[r.verdict] = rapport.verdicts.get(r.verdict, 0) + 1
                if mesures and not historique:
                    mesures.noter(famille, r.duree_us)
            elif genre == "comparables":
                nouvelle = base.garder_comparable(
                    valider(Comparable, preparer_comparable(brut, TypeDonnee.IMPORT)))
            else:
                d = {k: v for k, v in brut.items() if k in Taux.model_fields}
                nouvelle = base.garder_taux(valider(Taux, d))
            if nouvelle:
                rapport.acceptees += 1
            else:
                rapport.doublons += 1
        except ErreurValidation as e:
            rapport.erreurs.append((numero, " ; ".join(e.motifs)[:500]))
            if mesures and genre == "annonces" and not historique:
                mesures.noter("invalide", (time.perf_counter_ns() - debut) // 1000)
    if ignorees:
        rapport.avertissement += "Colonnes ignorées, non conservées : " + ", ".join(sorted(ignorees)[:20])
    with base.transaction() as cx:
        rapport.id = cx.execute(
            "INSERT INTO imports (genre, fichier, historique, total, acceptees, doublons, invalides,"
            " avertissement, cree_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (genre, rapport.fichier, int(historique), rapport.total, rapport.acceptees, rapport.doublons,
             len(rapport.erreurs), rapport.avertissement, iso(maintenant()))).lastrowid
        cx.executemany("INSERT INTO imports_erreurs VALUES (?, ?, ?)",
                       [(rapport.id, n, m) for n, m in rapport.erreurs])
    if mesures:
        mesures.vider()
    return rapport
