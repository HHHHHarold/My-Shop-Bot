"""Mesures de temps : réception -> COMMIT, et mise en file -> livraison."""
import math
import threading

from .stockage import BaseRadar, iso, maintenant


def centile(tries: list[int], p: float) -> int:
    """Rang le plus proche : une valeur réellement observée, jamais interpolée."""
    return tries[max(0, math.ceil(p / 100 * len(tries)) - 1)]


def resumer(durees_us: list[int]) -> dict:
    d = sorted(durees_us)
    if not d:
        return {"n": 0}
    return {"n": len(d), **{f"p{p}_ms": round(centile(d, p) / 1000, 2) for p in (50, 95, 99)},
            "max_ms": round(d[-1] / 1000, 2)}


class Mesures:
    """Garde les durées en mémoire et les écrit par paquets, hors du chemin mesuré."""

    def __init__(self, base: BaseRadar, paquet: int = 200):
        self.base, self.paquet = base, paquet
        self._attente: list[tuple[str, int, str]] = []
        self._verrou = threading.Lock()

    def noter(self, genre: str, duree_us: int):
        with self._verrou:
            self._attente.append((genre, duree_us, iso(maintenant())))
            plein = len(self._attente) >= self.paquet
        if plein:
            self.vider()

    def vider(self):
        with self._verrou:
            lot, self._attente = self._attente, []
        if lot:
            with self.base.transaction() as cx:
                cx.executemany("INSERT INTO mesures (genre, duree_us, cree_utc) VALUES (?, ?, ?)", lot)

    def resume(self, dernieres: int = 10_000) -> dict:
        self.vider()
        cx = self.base.cx
        genres = [x[0] for x in cx.execute("SELECT DISTINCT genre FROM mesures ORDER BY genre")]
        r = {g: resumer([x[0] for x in cx.execute(
            "SELECT duree_us FROM mesures WHERE genre = ? ORDER BY id DESC LIMIT ?", (g, dernieres))])
            for g in genres}
        r["livraison"] = resumer([x[0] for x in cx.execute(
            "SELECT CAST(ROUND((julianday(envoye_utc) - julianday(cree_utc)) * 86400e6) AS INTEGER)"
            " FROM envois WHERE etat = 'sent' ORDER BY id DESC LIMIT ?", (dernieres,))])
        return r
