"""Historique SQLite : chaque annonce n'est traitée et envoyée qu'une fois."""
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
"""


class Base:
    def __init__(self, chemin: str):
        self.cx = sqlite3.connect(chemin)
        self.cx.executescript(SCHEMA)

    def deja_vue(self, annonce_id: int) -> bool:
        return self.cx.execute("SELECT 1 FROM annonces WHERE id = ?",
                               (annonce_id,)).fetchone() is not None

    def enregistrer(self, annonce, profil: str, ev=None, envoyee: bool = False):
        self.cx.execute(
            "INSERT OR IGNORE INTO annonces (id, profil, marque, titre, taille, etat, prix,"
            " prix_marche, score, url, envoyee, vue_le) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (annonce.id, profil, annonce.marque, annonce.titre, annonce.taille, annonce.etat,
             annonce.prix, ev.prix_marche if ev else None, ev.score if ev else None,
             annonce.url, int(envoyee), datetime.now(timezone.utc).isoformat()),
        )
        self.cx.commit()
