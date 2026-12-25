"""Base SQLite : historique des annonces (pas de doublons), recherches et réglages."""
import json
import sqlite3
from datetime import datetime, timezone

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
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT);
"""


class Base:
    def __init__(self, chemin: str):
        self.cx = sqlite3.connect(chemin)
        self.cx.executescript(SCHEMA)

    def deja_envoyee(self, annonce_id: int) -> bool:
        """Une annonce écartée reste candidate : une autre recherche peut la vouloir."""
        return self.cx.execute("SELECT 1 FROM annonces WHERE id = ? AND envoyee = 1",
                               (annonce_id,)).fetchone() is not None

    def enregistrer(self, annonce, profil: str, ev=None, envoyee: bool = False):
        self.cx.execute(
            "INSERT OR REPLACE INTO annonces (id, profil, marque, titre, taille, etat, prix,"
            " prix_marche, score, url, envoyee, vue_le) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (annonce.id, profil, annonce.marque, annonce.titre, annonce.taille, annonce.etat,
             annonce.prix, ev.prix_marche if ev else None, ev.score if ev else None,
             annonce.url, int(envoyee), datetime.now(timezone.utc).isoformat()),
        )
        self.cx.commit()

    # --- recherches précises créées depuis Telegram
    def ajouter_recherche(self, r) -> int:
        cur = self.cx.execute(
            "INSERT INTO recherches (texte, profil, tailles, prix_max, etat_min, cree_le)"
            " VALUES (?,?,?,?,?,?)",
            (r.texte, r.profil, json.dumps(r.tailles, ensure_ascii=False), r.prix_max,
             r.etat_min, datetime.now(timezone.utc).isoformat()))
        self.cx.commit()
        return cur.lastrowid

    def recherches(self) -> list:
        from .config import Recherche
        lignes = self.cx.execute(
            "SELECT id, texte, profil, tailles, prix_max, etat_min FROM recherches ORDER BY id")
        return [Recherche(texte=t, profil=p, tailles=json.loads(ta or "[]"), prix_max=pm,
                          etat_min=em or "", id=i) for i, t, p, ta, pm, em in lignes]

    def supprimer_recherche(self, rid: int) -> bool:
        cur = self.cx.execute("DELETE FROM recherches WHERE id = ?", (rid,))
        self.cx.commit()
        return cur.rowcount > 0

    # --- réglages simples (pause)
    def lire(self, cle: str, defaut: str = "") -> str:
        ligne = self.cx.execute("SELECT valeur FROM reglages WHERE cle = ?", (cle,)).fetchone()
        return ligne[0] if ligne else defaut

    def ecrire(self, cle: str, valeur: str):
        self.cx.execute("INSERT OR REPLACE INTO reglages (cle, valeur) VALUES (?, ?)",
                        (cle, valeur))
        self.cx.commit()
