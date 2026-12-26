"""Base SQLite : historique des annonces (pas de doublons), recherches et réglages."""
import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS annonces (
    id INTEGER PRIMARY KEY,
    profil TEXT, marque TEXT, titre TEXT, taille TEXT, etat TEXT,
    prix REAL, prix_marche REAL, score REAL, url TEXT,
    envoyee INTEGER NOT NULL DEFAULT 0,
    vue_le TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recherches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    texte TEXT NOT NULL, profil TEXT, tailles TEXT, prix_max REAL, etat_min TEXT,
    cree_le TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS marche (cle TEXT PRIMARY KEY, annonces TEXT NOT NULL, lu_le TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vendeurs (id INTEGER PRIMARY KEY, avis INTEGER NOT NULL, note REAL, lu_le TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, indices TEXT NOT NULL, lu_le TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT);
"""
# Colonnes ajoutées après la première version : complétées dans les bases existantes.
AJOUTS = {
    "annonces": {"recherche_id": "INTEGER", "recherche_texte": "TEXT", "vendeur": "TEXT",
                 "message": "TEXT",   # texte de l'alerte, pour la réafficher
                 "avis": "TEXT",      # « oui » (favori), « non » (ignorée) ou vide
                 "regle": "TEXT"},    # ce que « Ignorer » a fait retenir, pour l'annuler
    "recherches": {"filtres": "TEXT"},
    "pages": {"photos": "TEXT"},
}


class Base:
    def __init__(self, chemin: str):
        self.cx = sqlite3.connect(chemin)
        self.cx.row_factory = sqlite3.Row
        self.cx.executescript(SCHEMA)
        for table, colonnes in AJOUTS.items():
            presentes = {c["name"] for c in self.cx.execute(f"PRAGMA table_info({table})")}
            for nom, type_ in colonnes.items():
                if nom not in presentes:
                    self.cx.execute(f"ALTER TABLE {table} ADD COLUMN {nom} {type_}")
        self.cx.commit()

    def deja_envoyee(self, annonce_id: int) -> bool:
        """Une annonce écartée reste candidate : une autre recherche peut la vouloir."""
        return self.cx.execute("SELECT 1 FROM annonces WHERE id = ? AND envoyee = 1",
                               (annonce_id,)).fetchone() is not None

    def enregistrer(self, annonce, recherche, ev=None, envoyee: bool = False, message: str = ""):
        valeurs = {
            "id": annonce.id, "marque": annonce.marque,
            "titre": annonce.titre, "taille": annonce.taille, "etat": annonce.etat,
            "prix": annonce.prix, "prix_marche": ev.prix_marche if ev else None,
            "score": ev.score if ev else None, "url": annonce.url, "envoyee": int(envoyee),
            "vue_le": datetime.now(timezone.utc).isoformat(), "recherche_id": recherche.id,
            "recherche_texte": recherche.texte, "vendeur": annonce.vendeur, "message": message}
        # Sur une annonce déjà connue, ton avis (favori, ignorée) est conservé.
        # Le texte déjà affiché aussi : « Annuler » en a besoin pour le remettre.
        maj = {k: f"excluded.{k}" for k in valeurs}
        maj["message"] = "COALESCE(NULLIF(excluded.message, ''), message)"
        self.cx.execute(
            f"INSERT INTO annonces ({', '.join(valeurs)}) VALUES ({', '.join('?' * len(valeurs))})"
            f" ON CONFLICT(id) DO UPDATE SET {', '.join(f'{k} = {v}' for k, v in maj.items())}",
            tuple(valeurs.values()))
        self.cx.commit()

    # --- ton avis sur les annonces
    def annonce(self, aid: int) -> sqlite3.Row | None:
        return self.cx.execute("SELECT * FROM annonces WHERE id = ?", (aid,)).fetchone()

    def noter(self, aid: int, avis: str | None, regle: dict | None = None):
        self.cx.execute("UPDATE annonces SET avis = ?, regle = ?, vue_le = ? WHERE id = ?",
                        (avis, json.dumps(regle, ensure_ascii=False) if regle else None,
                         datetime.now(timezone.utc).isoformat(), aid))
        self.cx.commit()

    def favoris(self, maximum: int = 10) -> list[sqlite3.Row]:
        return self.cx.execute("SELECT * FROM annonces WHERE avis = 'oui'"
                               " ORDER BY vue_le DESC LIMIT ?", (maximum,)).fetchall()

    def ignorees(self) -> list[sqlite3.Row]:
        return self.cx.execute("SELECT id, vendeur, titre FROM annonces"
                               " WHERE avis = 'non'").fetchall()

    def vendeurs_masques(self) -> list[str]:
        return json.loads(self.lire("vendeurs_masques", "[]"))

    def masquer_vendeur(self, nom: str, masque: bool = True):
        noms = [v for v in self.vendeurs_masques() if v != nom] + ([nom] if masque else [])
        self.ecrire("vendeurs_masques", json.dumps(noms, ensure_ascii=False))

    # --- recherches précises créées depuis Telegram
    def ajouter_recherche(self, r) -> int:
        cur = self.cx.execute(
            "INSERT INTO recherches (texte, tailles, prix_max, etat_min, cree_le, filtres)"
            " VALUES (?,?,?,?,?,?)",
            (r.texte, json.dumps(r.tailles, ensure_ascii=False), r.prix_max,
             r.etat_min, datetime.now(timezone.utc).isoformat(),
             json.dumps(r.filtres, ensure_ascii=False)))
        self.cx.commit()
        return cur.lastrowid

    def recherches(self) -> list:
        from .config import Recherche
        return [Recherche(texte=x["texte"],
                          tailles=json.loads(x["tailles"] or "[]"), prix_max=x["prix_max"],
                          etat_min=x["etat_min"] or "", id=x["id"],
                          filtres=json.loads(x["filtres"] or "{}"))
                for x in self.cx.execute("SELECT * FROM recherches ORDER BY id")]

    def recherche(self, rid: int | None):
        return next((r for r in self.recherches() if r.id == rid), None)

    def modifier_recherche(self, r):
        self.cx.execute(
            "UPDATE recherches SET texte = ?, tailles = ?, prix_max = ?,"
            " etat_min = ?, filtres = ? WHERE id = ?",
            (r.texte, json.dumps(r.tailles, ensure_ascii=False), r.prix_max,
             r.etat_min, json.dumps(r.filtres, ensure_ascii=False), r.id))
        self.cx.commit()

    def supprimer_recherche(self, rid: int) -> bool:
        cur = self.cx.execute("DELETE FROM recherches WHERE id = ?", (rid,))
        self.cx.commit()
        return cur.rowcount > 0

    # --- annonces qui servent à estimer un prix habituel
    def marche(self, cle: str, heures: float) -> list | None:
        """Les annonces gardées pour cette marque et ce type, None si absentes ou trop vieilles."""
        from .collecte import Annonce
        limite = (datetime.now(timezone.utc) - timedelta(hours=heures)).isoformat()
        ligne = self.cx.execute("SELECT annonces FROM marche WHERE cle = ? AND lu_le > ?",
                                (cle, limite)).fetchone()
        return [Annonce(**a) for a in json.loads(ligne["annonces"])] if ligne else None

    def garder_marche(self, cle: str, annonces: list):
        self.cx.execute("INSERT OR REPLACE INTO marche VALUES (?, ?, ?)", (
            cle, json.dumps([asdict(a) for a in annonces], ensure_ascii=False),
            datetime.now(timezone.utc).isoformat()))
        self.cx.commit()

    # --- étoiles des vendeurs (rien d'autre n'est gardé de leur profil)
    def vendeur(self, vid: int, heures: float) -> tuple[int, float | None] | None:
        limite = (datetime.now(timezone.utc) - timedelta(hours=heures)).isoformat()
        ligne = self.cx.execute("SELECT avis, note FROM vendeurs WHERE id = ? AND lu_le > ?",
                                (vid, limite)).fetchone()
        return (ligne["avis"], ligne["note"]) if ligne else None

    def garder_vendeur(self, vid: int, avis: int, note: float | None):
        self.cx.execute("INSERT OR REPLACE INTO vendeurs VALUES (?, ?, ?, ?)",
                        (vid, avis, note, datetime.now(timezone.utc).isoformat()))
        self.cx.commit()

    # --- indices relevés sur la page d'une annonce, et dernières annonces écartées
    def page(self, aid: int, heures: float) -> tuple[list[tuple[int, str]], list[str]] | None:
        limite = (datetime.now(timezone.utc) - timedelta(hours=heures)).isoformat()
        ligne = self.cx.execute("SELECT indices, photos FROM pages WHERE id = ? AND lu_le > ?"
                                " AND photos IS NOT NULL",
                                (aid, limite)).fetchone()
        if ligne is None:
            return None
        return [tuple(i) for i in json.loads(ligne["indices"])], json.loads(ligne["photos"])

    def garder_page(self, aid: int, indices: list, photos: list[str]):
        self.cx.execute("INSERT OR REPLACE INTO pages (id, indices, lu_le, photos) VALUES (?, ?, ?, ?)", (
            aid, json.dumps(indices, ensure_ascii=False), datetime.now(timezone.utc).isoformat(),
            json.dumps(photos)))
        self.cx.commit()

    def ecartees(self) -> list[dict]:
        return json.loads(self.lire("dernieres_ecartees", "[]"))

    def noter_ecartee(self, annonce, raisons: list[str], maximum: int = 8):
        avant = self.ecartees()
        if any(e["id"] == annonce.id and e["raisons"] == raisons for e in avant):
            return
        nouvelle = {"id": annonce.id, "titre": annonce.titre, "url": annonce.url,
                    "prix": annonce.prix, "raisons": raisons}
        suite = [nouvelle] + [e for e in avant if e["id"] != annonce.id]
        self.ecrire("dernieres_ecartees", json.dumps(suite[:maximum], ensure_ascii=False))

    # --- réglages simples (pause)
    def lire(self, cle: str, defaut: str = "") -> str:
        ligne = self.cx.execute("SELECT valeur FROM reglages WHERE cle = ?", (cle,)).fetchone()
        return ligne[0] if ligne else defaut

    def collecte_active(self) -> bool:
        """Lecture automatique de Vinted : coupée tant que tu ne l'as pas rallumée."""
        return self.lire("collecte", "0") == "1"

    def ecrire(self, cle: str, valeur: str):
        self.cx.execute("INSERT OR REPLACE INTO reglages (cle, valeur) VALUES (?, ?)",
                        (cle, valeur))
        self.cx.commit()
