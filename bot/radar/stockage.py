"""Base du radar (SQLite, mode WAL) : migrations, transactions et lectures."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import regles
from .cote import ComparableNorm
from .modeles import Comparable, ErreurValidation, Profil, Taux, valider
from .texte import normaliser, url_canonique

MIGRATIONS = Path(__file__).parent / "migrations"


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    """Format fixe : l'ordre du texte est celui du temps."""
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def lire_iso(texte: str) -> datetime:
    return datetime.fromisoformat(texte.replace("Z", "+00:00"))


def en_json(objet) -> str:
    return json.dumps(objet, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


class BaseRadar:
    """Une connexion par fil d'exécution. Les écritures passent une par une."""

    def __init__(self, chemin: str | Path):
        self.chemin = Path(chemin)
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._ouvertes: list[sqlite3.Connection] = []
        # SQLite ferait patienter par paliers ; ce verrou sert les fils dès que possible.
        self._ecriture = threading.Lock()
        self._profils: tuple[int, list] = (-1, [])
        self._migrer()

    @property
    def cx(self) -> sqlite3.Connection:
        cx = getattr(self._local, "cx", None)
        if cx is None:
            cx = sqlite3.connect(self.chemin, isolation_level=None, timeout=15,
                                 check_same_thread=False)
            cx.row_factory = sqlite3.Row
            cx.execute("PRAGMA journal_mode = WAL")
            cx.execute("PRAGMA synchronous = FULL")  # un COMMIT annoncé survit à une coupure
            cx.execute("PRAGMA foreign_keys = ON")
            self._local.cx = cx
            self._ouvertes.append(cx)
        return cx

    def fermer(self):
        for cx in self._ouvertes:
            cx.close()
        self._ouvertes.clear()
        self._local = threading.local()

    @contextmanager
    def transaction(self):
        with self._ecriture:
            cx = self.cx
            cx.execute("BEGIN IMMEDIATE")
            try:
                yield cx
                cx.execute("COMMIT")
            except BaseException:
                if cx.in_transaction:
                    cx.execute("ROLLBACK")
                raise

    def _migrer(self):
        with self.transaction() as cx:
            version = cx.execute("PRAGMA user_version").fetchone()[0]
            fichiers = sorted(MIGRATIONS.glob("*.sql"))
            if version > len(fichiers):
                raise RuntimeError("Cette base vient d'une version plus récente du bot.")
            for numero, fichier in enumerate(fichiers[version:], version + 1):
                instruction = ""
                for ligne in fichier.read_text(encoding="utf-8").splitlines(keepends=True):
                    instruction += ligne
                    if sqlite3.complete_statement(instruction):
                        cx.execute(instruction)
                        instruction = ""
                cx.execute(f"PRAGMA user_version = {numero}")
            contenu = en_json(regles.PARAMETRES)
            cx.execute("INSERT OR IGNORE INTO regles_versions VALUES (?, ?, ?)",
                       (regles.VERSION, contenu, iso(maintenant())))
            connu = cx.execute("SELECT contenu FROM regles_versions WHERE version = ?",
                               (regles.VERSION,)).fetchone()[0]
            if connu != contenu:
                raise RuntimeError("Les règles ont changé sans nouveau numéro de version.")

    # --- profils : chaque modification crée une version, les anciennes restent lisibles
    def profils(self) -> list[dict]:
        return [{**dict(x), "profil": Profil.model_validate_json(x["contenu"])} for x in self.cx.execute(
            "SELECT p.*, v.contenu, v.cree_utc FROM profils p JOIN profils_versions v"
            " ON v.profil_id = p.id AND v.version = p.version ORDER BY p.actif DESC, p.id")]

    def profil(self, pid: str) -> dict | None:
        return next((p for p in self.profils() if p["id"] == pid), None)

    def profils_actifs(self, cx) -> list[regles.ProfilNorm]:
        revision = cx.execute("SELECT valeur FROM meta WHERE cle = 'revision_profils'").fetchone()[0]
        if self._profils[0] != revision:
            self._profils = (revision, [
                regles.ProfilNorm.de(p["id"], p["version"], p["profil"])
                for p in self.profils() if p["actif"]])
        return self._profils[1]

    def garder_profil(self, profil: Profil, pid: str | None = None, exemple: bool = False) -> str:
        contenu = profil.model_dump_json()
        with self.transaction() as cx:
            if pid is None:
                base = pid = normaliser(profil.nom).replace(" ", "-")[:60] or "profil"
                n = 1
                while cx.execute("SELECT 1 FROM profils WHERE id = ?", (pid,)).fetchone():
                    n += 1
                    pid = f"{base}-{n}"
            ligne = cx.execute("SELECT p.version, v.contenu FROM profils p JOIN profils_versions v ON"
                               " v.profil_id = p.id AND v.version = p.version WHERE p.id = ?",
                               (pid,)).fetchone()
            if ligne and ligne["contenu"] == contenu:
                return pid
            version = ligne["version"] + 1 if ligne else 1
            cx.execute("INSERT INTO profils (id, exemple, version) VALUES (?, ?, ?)"
                       " ON CONFLICT(id) DO UPDATE SET version = excluded.version",
                       (pid, int(exemple), version))
            cx.execute("INSERT INTO profils_versions VALUES (?, ?, ?, ?)",
                       (pid, version, contenu, iso(maintenant())))
            self._reviser(cx)
        return pid

    def activer_profil(self, pid: str, actif: bool):
        with self.transaction() as cx:
            cx.execute("UPDATE profils SET actif = ? WHERE id = ?", (int(actif), pid))
            self._reviser(cx)

    @staticmethod
    def _reviser(cx):
        cx.execute("UPDATE meta SET valeur = valeur + 1 WHERE cle = 'revision_profils'")

    # --- comparables
    def garder_comparable(self, c: Comparable) -> bool:
        """Ajoute ou met à jour une vente. Renvoie False si rien n'a changé."""
        cle = f"url:{url_canonique(c.url)}" if c.url else f"ref:{normaliser(c.reference)}"
        contenu = c.model_dump_json()
        with self.transaction() as cx:
            connu = cx.execute("SELECT type, contenu FROM comparables WHERE id = ?", (c.id,)).fetchone()
            if connu and connu["contenu"] == contenu:
                return False
            if connu and (connu["type"] == "synthetique") != (c.type == "synthetique"):
                raise ErreurValidation(["cet id existe déjà : une donnée fictive et une vraie ne se "
                                        "remplacent pas"])
            cx.execute("INSERT INTO comparables VALUES (?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                       " ON CONFLICT(id) DO UPDATE SET version = version + 1, type = excluded.type,"
                       " cle_vente = excluded.cle_vente, date = excluded.date, statut = excluded.statut,"
                       " marche = excluded.marche, categorie_n = excluded.categorie_n,"
                       " marque_n = excluded.marque_n, modele_n = excluded.modele_n,"
                       " contenu = excluded.contenu, maj_utc = excluded.maj_utc",
                       (c.id, c.type, cle, c.date.isoformat(), c.statut, c.marche,
                        normaliser(c.categorie), normaliser(c.marque), normaliser(c.modele), contenu,
                        iso(maintenant())))
        return True

    def activer_comparable(self, cid: str, actif: bool):
        with self.transaction() as cx:
            cx.execute("UPDATE comparables SET actif = ? WHERE id = ?", (int(actif), cid))

    def candidats(self, cx, categories, marques, modeles, jours_utiles: str) -> list[ComparableNorm]:
        """Même catégorie, marque et modèle. Les plus vieilles que la période sont inutiles à lire,
        sauf les 50 plus récentes d'entre elles, gardées pour expliquer leur exclusion."""
        def trous(x):
            return ",".join("?" * len(x))
        ou = (f"categorie_n IN ({trous(categories)}) AND marque_n IN ({trous(marques)})"
              f" AND modele_n IN ({trous(modeles)}) AND actif = 1")
        valeurs = [*categories, *marques, *modeles, jours_utiles]
        lignes = cx.execute(f"SELECT contenu, cle_vente FROM comparables WHERE {ou} AND date >= ?",
                            valeurs).fetchall()
        lignes += cx.execute(f"SELECT contenu, cle_vente FROM comparables WHERE {ou} AND date < ?"
                             " ORDER BY date DESC LIMIT 50", valeurs).fetchall()
        return [_comparable(x["contenu"], x["cle_vente"]) for x in lignes]

    def comparables(self, limite: int = 500) -> list[dict]:
        return [{**dict(x), "c": Comparable.model_validate_json(x["contenu"])} for x in self.cx.execute(
            "SELECT * FROM comparables ORDER BY maj_utc DESC, id LIMIT ?", (limite,))]

    # --- taux de change fournis à la main ou par fichier
    def garder_taux(self, t: Taux) -> bool:
        with self.transaction() as cx:
            avant = cx.execute("SELECT taux, source FROM taux WHERE de = ? AND vers = ? AND date = ?",
                               (t.de, t.vers, t.date.isoformat())).fetchone()
            if avant and tuple(avant) == (str(t.taux), t.source):
                return False
            cx.execute("INSERT OR REPLACE INTO taux VALUES (?, ?, ?, ?, ?)",
                       (t.de, t.vers, t.date.isoformat(), str(t.taux), t.source))
        return True

    def taux(self, cx=None) -> list[Taux]:
        return [valider(Taux, dict(x)) for x in
                (cx or self.cx).execute("SELECT * FROM taux ORDER BY date DESC LIMIT 200")]

    # --- lectures pour l'écran, Telegram et l'export
    def compter(self) -> dict[str, int]:
        compte = dict.fromkeys(("ALERTE", "A_VERIFIER", "REJET"), 0)
        compte.update((x[0], x[1]) for x in self.cx.execute(
            "SELECT verdict, COUNT(*) FROM annonces WHERE suivi != 'ignore' GROUP BY verdict"))
        return compte

    def annonces(self, verdict: str, limite: int = 100, ignorees: bool = False) -> list[dict]:
        """Marge prudente, puis confiance, puis fraîcheur connue, puis numéro."""
        return [dict(x) for x in self.cx.execute(
            "SELECT * FROM annonces WHERE verdict = ? AND (? OR suivi != 'ignore')"
            " ORDER BY marge_ref_e4 IS NULL, marge_ref_e4 DESC, confiance_rang DESC,"
            " publication_utc IS NULL, publication_utc DESC, id LIMIT ?", (verdict, ignorees, limite))]

    def annonce(self, aid: int) -> dict | None:
        x = self.cx.execute("SELECT * FROM annonces WHERE id = ?", (aid,)).fetchone()
        return dict(x) if x else None

    def decisions(self, passage_id: int) -> list[dict]:
        lignes = [{**dict(x), "motifs": json.loads(x["motifs"]), "detail": json.loads(x["detail"])}
                  for x in self.cx.execute("SELECT * FROM decisions WHERE passage_id = ? ORDER BY id",
                                           (passage_id,))]
        return lignes

    def suivre(self, aid: int, suivi: str) -> bool:
        if suivi not in ("", "vu", "ignore", "achete"):
            raise ValueError("suivi inconnu")
        with self.transaction() as cx:
            return cx.execute("UPDATE annonces SET suivi = ?, suivi_utc = ? WHERE id = ?",
                              (suivi, iso(maintenant()), aid)).rowcount > 0


_CACHE: dict[tuple[str, str], ComparableNorm] = {}


def _comparable(contenu: str, cle: str) -> ComparableNorm:
    """Le contenu ne change jamais sans changer de texte : le relire deux fois est inutile."""
    x = _CACHE.get((contenu, cle))
    if x is None:
        if len(_CACHE) > 20_000:
            _CACHE.clear()
        x = _CACHE[contenu, cle] = ComparableNorm.de(Comparable.model_validate_json(contenu), cle)
    return x
