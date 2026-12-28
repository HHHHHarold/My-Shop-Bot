from types import SimpleNamespace

import pytest

from bot import main
from bot.collecte import Annonce, VintedBloque
from bot.config import Recherche
from bot.db import Base
from bot.main import traiter
from bot.marche import fiabiliser, type_article
from bot.telegram import formater

MM = "Maison Margiela"


def annonce(i, titre, prix, marque=MM, etat="Très bon état", vid=0):
    return Annonce(i, titre, marque, "42", etat, prix, prix + 1, "EUR", "u", "", "v", vid)


class Vinted:
    def page(self, url):
        return ""

    def __init__(self, resultats):
        self.resultats, self.demandes = resultats, []

    def rechercher(self, texte, nombre=48, page=1):
        self.demandes.append(texte)
        r = self.resultats.get(texte, [])
        if isinstance(r, Exception):
            raise r
        return r if page == 1 else []


@pytest.fixture
def lancer(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "envoyer", lambda *a: True)
    base = Base(str(tmp_path / "t.db"))
    c = SimpleNamespace(reglages={}, etats_bonus={}, telegram_token="t", telegram_chat_id="1")

    def _lancer(vinted, texte="Margiela"):
        b = traiter(c, base, vinted, Recherche(texte))
        return {a.id: ev for a, ev in b.candidates}, b
    return _lancer


@pytest.mark.parametrize("titre, attendu", [
    ("Chaussettes Tabi", "chaussettes"), ("Parfum Replica Jazz Club", "parfum"),
    ("Eau de toilette Replica", "parfum"), ("Sneakers Replica", "baskets"),
    ("Chaussures bottines Tabi", "bottes"), ("Chaussures Tabi", "chaussures"),
    ("Sac 5AC", "sac"), ("Porte-cartes cuir", "portefeuille"), ("Veste en jean", "veste"),
    ("Jean jacket", "veste"), ("Jean droit", "jean"), ("Tee-shirt blanc", "t-shirt"),
    ("Sweat-shirt gris", "sweat"), ("White shirt", "chemise"), ("Pull en jersey", "pull"),
    ("Maison Margiela Tabi", None), ("Top état", None),
])
def test_type_article(titre, attendu):
    assert type_article(titre, MM) == attendu


def test_la_marque_n_est_pas_un_type():
    assert type_article("Polo Ralph Lauren chemise", "Polo Ralph Lauren") == "chemise"


def test_chaque_article_est_compare_a_ses_semblables(lancer):
    """Le cas signalé : 142 € affichés pour des chaussettes, un parfum et des chaussures."""
    melange = [annonce(1, "Chaussettes Tabi", 20), annonce(2, "Parfum Replica", 60),
               annonce(3, "Bottines Tabi", 300), annonce(4, "Maison Margiela", 50)] + [
        annonce(i, "Sac 5AC", 400, ) for i in range(5, 12)]
    vinted = Vinted({
        "Margiela": melange,
        "chaussettes Maison Margiela": [annonce(i, "Chaussettes", 35) for i in range(100, 108)]
        + [annonce(150, "Baskets", 900), annonce(151, "Chaussettes", 1, "MM6")],
        "parfum Maison Margiela": [annonce(i, "Parfum", 70) for i in range(200, 210)],
        "bottes Maison Margiela": [annonce(300, "Bottes", 500)],  # trop peu pour conclure
    })
    evs, _ = lancer(vinted)
    assert (evs[1].prix_marche, evs[2].prix_marche) == (35, 70)
    assert evs[3] is None and evs[4] is None
    assert "Prix habituel : 35 € (8 annonces de chaussettes Maison Margiela)" in formater(evs[1])
    nombre = len(vinted.demandes)
    lancer(vinted)
    assert len(vinted.demandes) == nombre + 1  # les prix habituels sont gardés un jour


def test_resserre_sur_le_modele(lancer):
    lues = [annonce(i, "Baskets Replica", 200) for i in range(1, 8)] + [
        annonce(i, "Baskets Future", 600) for i in range(11, 21)]
    evs, _ = lancer(Vinted({"Margiela": lues}))
    assert evs[1].prix_marche == 200 and "« replica »" in evs[1].reference
    assert evs[11].prix_marche == 600


def test_titre_sans_type_dans_une_recherche_precise(lancer):
    lues = [annonce(i, "Beaufort" if i % 2 else "Veste Beaufort", 100, "Barbour")
            for i in range(1, 10)]
    evs, _ = lancer(Vinted({"Barbour Beaufort": lues}), "Barbour Beaufort")
    assert evs[1].prix_marche == 100


def test_marque_seule_un_titre_sans_type_est_compare_a_son_modele(lancer):
    """« Barbour Bedale » dans une recherche « Barbour » : comparé aux Bedale, pas aux autres."""
    def b(i, titre, prix):
        return annonce(i, titre, prix, "Barbour")
    vinted = Vinted({
        "Barbour": [b(1, "Barbour Bedale", 60), b(2, "Bedale", 118), b(3, "Bedale vert", 121),
                    b(4, "Barbour homme", 20), b(5, "Barbour Ashby", 30)],
        "bedale Barbour": [b(20 + i, "Veste Bedale" if i % 2 else "Bedale", 120)
                           for i in range(10)] + [b(40, "Casquette Bedale", 15)]})
    evs, bilan = lancer(vinted, "Barbour")
    assert evs[1].prix_marche == 120 and evs[1].reference == "Barbour « bedale »"
    assert evs[4] is None and evs[5] is None  # rien de sûr : pas de prix habituel
    assert bilan.ids_envoyes == {1}
    assert vinted.demandes == ["Barbour", "bedale Barbour"]


def test_blocage_pendant_la_lecture_des_prix(lancer):
    vinted = Vinted({"Margiela": [annonce(1, "Sac", 9), annonce(2, "Parfum", 9)],
                     "sac Maison Margiela": VintedBloque("403")})
    evs, b = lancer(vinted)
    assert evs == {1: None, 2: None} and isinstance(b.erreur, VintedBloque)
    assert vinted.demandes == ["Margiela", "sac Maison Margiela"]  # on n'insiste pas


def groupe(prix, **k):
    return [annonce(100 + i, "Pull", p, **k) for i, p in enumerate(prix)]


def test_groupe_fiable():
    cible = annonce(1, "Pull", 50)
    assert len(fiabiliser(cible, groupe([90, 95, 100, 100, 105, 110, 100, 95]), 8)) == 8
    assert fiabiliser(cible, groupe([100] * 4), 8) == []                    # trop peu
    assert len(fiabiliser(cible, groupe([90, 100, 100, 110, 105]), 8)) == 5  # peu, mais d'accord
    assert fiabiliser(cible, groupe([60, 100, 110, 120, 40]), 8) == []      # peu, et mélangé
    assert fiabiliser(cible, groupe([40, 45, 50, 60, 140, 150, 160, 110]), 8) == []  # trop mélangé
    gardees = fiabiliser(cible, groupe([100] * 8 + [2, 999]), 8)            # prix aberrants
    assert {a.prix for a in gardees} == {100}


def test_un_vendeur_ne_fait_pas_le_marche():
    assert fiabiliser(annonce(1, "Pull", 50), groupe([200] * 10, vid=7), 8) == []


def test_un_article_porte_n_est_pas_compare_a_du_neuf():
    neufs = groupe([200] * 10, etat="Neuf avec étiquette")
    assert fiabiliser(annonce(1, "Pull", 100), neufs, 8) == []
    portes = [annonce(300 + i, "Pull", 100) for i in range(8)]
    assert {a.prix for a in fiabiliser(annonce(1, "Pull", 100), neufs + portes, 8)} == {100}
    neuf = annonce(1, "Pull", 100, etat="Neuf avec étiquette")
    assert {a.prix for a in fiabiliser(neuf, neufs + portes, 8)} == {200}


@pytest.mark.parametrize("titre", ["Lot de 3 pulls", "Lot pulls", "Pull à réparer",
                                   "Pull pour pièces", "Pull réplique"])
def test_lots_et_articles_abimes_a_part(lancer, titre):
    """Ni proposés comme bonnes affaires, ni comptés dans le prix habituel."""
    normaux = [annonce(i, "Pull", 100) for i in range(10, 20)]
    evs, b = lancer(Vinted({"Margiela": [annonce(1, titre, 20), annonce(2, "Pull", 50), *normaux]}))
    assert evs.get(1) is None and b.ids_envoyes == {2}
    assert fiabiliser(annonce(1, "Pull", 50), [annonce(i, titre, 20) for i in range(50, 60)], 8) == []


@pytest.mark.parametrize("titre, marque, attendu", [
    ("Satisfy Running Gloves", "SATISFY", "gants"),  # vu en vrai, comparé à des baskets
    ("Satisfy running", "SATISFY", None),
    ("Chaussures de running Satisfy", "SATISFY", "baskets"),
    ("Satisfy PeaceShell Trail Cap", "SATISFY", "casquette"),
    ("Capuche Barbour pour veste", "Barbour", "capuche"),
    ("Veste Barbour avec capuche", "Barbour", "veste"),
    ("Barbour dog coat", "Barbour", "manteau pour chien"),
    ("Doublure Barbour gilet", "Barbour", "doublure"),
])
def test_ne_pas_confondre_avec_une_piece_plus_chere(titre, marque, attendu):
    assert type_article(titre, marque) == attendu
