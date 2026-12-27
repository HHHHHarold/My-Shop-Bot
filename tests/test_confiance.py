import io
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image

from bot import claviers
from bot.collecte import Annonce, ClientVinted, ErreurCollecte
from bot.confiance import (Page, Vendeur, indices_page, indices_texte, indices_vendeur, lire_page,
                           lire_profil)
from bot.config import Recherche
from bot.montage import assembler
from test_boutons import Telephone, jpeg


def annonce(i, vid, prix=50, titre="Veste"):
    return Annonce(i, f"{titre} {i}", "Barbour", "M", "Bon état", prix, prix + 3, "EUR", f"https://x/{i}", "p",
                   f"v{vid}", vid)


BONS = {"feedback_count": 42, "feedback_reputation": 0.96}


@pytest.fixture
def tel(tmp_path, monkeypatch):
    t = Telephone(tmp_path, monkeypatch)
    t.profils, t.lus = {}, []

    def vendeur(vid):
        t.lus.append(vid)
        p = t.profils.get(vid, BONS)
        if isinstance(p, Exception):
            raise p
        return p
    t.vendeur = vendeur
    t.pages, t.pages_lues = {}, []

    def lire(url):
        t.pages_lues.append(url)
        return t.pages.get(int(url.rsplit("/")[-1]), page())
    t.page = lire
    t.base.ajouter_recherche(Recherche("Barbour", prix_max=80))
    return t


def alertes(tel):
    return [m.texte for m in tel.ecran.values() if m.photo]


def test_lire_profil():
    assert lire_profil(BONS) == Vendeur(42, 4.8)
    assert lire_profil({"feedback_count": 0, "feedback_reputation": 0}) == Vendeur(0, None)
    assert lire_profil({"positive_feedback_count": 3}) == Vendeur(3, None)
    assert lire_profil({"login": "x"}) is None


def page(photos=4, description="Veste portée deux hivers, très bien entretenue."):
    galerie = [{"data": {"photos": [{"url": f"p{i}"} for i in range(photos)]}, "name": "gallery"},
               {"data": {"photos": [{"url": "autre"}] * 9}, "name": "similar"}]
    donnees = json.dumps(json.dumps(galerie))
    moitie = len(donnees) // 2
    while donnees[moitie - 1] == "\\":
        moitie += 1
    return ('<script type="application/ld+json">' + json.dumps(
        {"@type": "Product", "description": description}) + "</script>"
        f'<script>self.__next_f.push([1,{donnees[:moitie]}"])</script>'
        f'<script>self.__next_f.push([1,"{donnees[moitie:]}])</script>')


def test_lire_page():
    assert lire_page(page(3, "Très jolie")) == Page(["p0", "p1", "p2"], "Très jolie")
    assert lire_page("<html>autre chose</html>") == Page(None, None)
    assert indices_page(Page(None, None)) == []  # illisible n'est pas suspect


@pytest.mark.parametrize("texte, points", [
    # honnêtes
    ("Baskets Replica Maison Margiela, cuir, portées 3 fois", 0),
    ("Pas de paiement hors Vinted, merci", 0), ("Je refuse tout virement", 0),
    ("Paiement hors Vinted refusé", 0), ("Aucune contrefaçon, facture disponible", 0),
    ("Doublure imitation fourrure, longueur 72 cm, réf 0612345", 0),
    ("Mesures 06 07 08, poitrine 52", 0), ("Main propre possible à Lyon", 0),
    # arnaques
    ("Contactez-moi sur WhatsApp", 3), ("écris moi au 06 12 34 56 78", 3),
    ("infos : jean.dupont@gmail.com", 3), ("Paiement par PayPal entre proches", 3),
    ("Sac qualité miroir", 3), ("article non authentique", 3),
    ("Réplique très fidèle", 3), ("Vendu pour pièces, fermeture cassée", 3),
    ("Une couture à réparer", 2), ("Rien à réparer", 0), ("Ce n'est pas une réplique", 0),
    ("photos non contractuelles", 2), ("Remise en main propre uniquement", 1),
])
def test_indices_texte(texte, points):
    assert sum(p for p, _ in indices_texte(texte)) == points


@pytest.mark.parametrize("vendeur, points", [
    (Vendeur(0, None), 2), (Vendeur(1, 1.0), 0), (Vendeur(4, 5.0), 0), (Vendeur(30, 3.5), 2),
    (Vendeur(30, 2.5), 3), (Vendeur(42, 4.8), 0),
])
def test_indices_vendeur(vendeur, points):
    assert sum(p for p, _ in indices_vendeur(vendeur)) == points


NOUVEAU = {"feedback_count": 0, "feedback_reputation": 0}


@pytest.mark.parametrize("profil, contenu, montree", [
    (NOUVEAU, page(), True),                          # débutant honnête : averti, pas écarté
    (NOUVEAU, page(photos=1), False),
    (NOUVEAU, page(description="Photos générées par IA"), False),
    ({"feedback_count": 3, "feedback_reputation": 1}, page(1, "Neuf"), True),
    ({"feedback_count": 3, "feedback_reputation": 1}, page(description="whatsapp svp"), False),
])
def test_les_indices_se_cumulent(tel, profil, contenu, montree):
    tel.profils[7], tel.pages[1] = profil, contenu
    tel.annonces = [annonce(1, 7, prix=5)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == montree
    if montree:
        assert "Attention" in alertes(tel)[0]


def test_un_prix_tres_bas_ne_compte_jamais(tel):
    tel.profils[7] = {"feedback_count": 1, "feedback_reputation": 1}
    tel.annonces = [annonce(1, 7, prix=3)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 1 and "Attention" not in alertes(tel)[0]


def test_plusieurs_photos_dans_l_alerte(tel):
    tel.annonces = [annonce(1, 8)]
    tel.veilleur.passe_complete()
    assert Image.open(io.BytesIO(tel.derniere_photo)).size == (1210, 1610)  # quatre photos
    tel.pages[2] = page(photos=1)
    tel.annonces = [annonce(2, 8)]
    tel.veilleur.passe_complete()
    assert tel.derniere_photo == "p"  # une seule : l'adresse suffit


@pytest.mark.parametrize("nombre, taille", [(2, (1210, 800)), (3, (1360, 1210)), (6, (1210, 1610))])
def test_montage(nombre, taille):
    assert Image.open(io.BytesIO(assembler([jpeg()] * nombre))).size == taille
    assert assembler([jpeg(), b"pas une image"]) is None


def test_photos_lues_seulement_chez_vinted():
    with pytest.raises(ErreurCollecte):
        ClientVinted().image("https://exemple.fr/a.jpg")


def test_les_pages_sont_lues_une_seule_fois(tel):
    tel.annonces = [annonce(1, 7), annonce(2, 8)]
    tel.veilleur.passe_complete()
    tel.ecrire(claviers.VERIFIER)
    assert tel.pages_lues == ["https://x/1", "https://x/2"]


def test_meme_article_en_plusieurs_exemplaires(tel):
    tel.profils = {7: NOUVEAU}
    tel.annonces = [replace(annonce(i, 7), titre="Sac 5AC") for i in range(1, 4)]
    tel.veilleur.passe_complete()
    assert alertes(tel) == [] and tel.pages_lues == []  # déjà sûr, la page est inutile
    tel.ecrire(claviers.ARNAQUES)
    tel.toucher("écartées")
    assert "sans aucun avis, même article en ligne plusieurs fois" in tel.dernier.texte


def test_annonce_suspecte_ecartee_partout(tel):
    tel.profils[7], tel.pages[1] = NOUVEAU, page(photos=1)
    tel.annonces = [annonce(1, 7), annonce(2, 8)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 1 and "4,8/5 (42 avis)" in alertes(tel)[0]
    tel.ecrire(claviers.VERIFIER)
    assert "1 bonne affaire sur 1 annonce" in tel.dernier.texte and "1 annonce écartée" in tel.dernier.texte
    assert all("Veste 1" not in t for t in alertes(tel))
    assert sorted(tel.lus) == [7, 8]  # chaque profil n'est lu qu'une fois


def test_desactiver(tel):
    tel.profils[7] = {"feedback_count": 0}
    tel.annonces = [annonce(1, 7)]
    tel.ecrire(claviers.ARNAQUES)
    assert "activé" in tel.dernier.texte
    tel.toucher("Désactiver")
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 1 and "Vendeur" not in alertes(tel)[0] and tel.lus == []
    tel.toucher("Activer", tel.ecran[1])
    assert tel.base.lire("anti_arnaques") == "1"


def test_profils_illisibles_n_arretent_pas_les_alertes(tel):
    tel.profils = {7: ErreurCollecte("403"), 8: ErreurCollecte("403")}
    tel.annonces = [annonce(1, 7), annonce(2, 8)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 2 and all("non vérifié" in t for t in alertes(tel))
    assert tel.lus == [7]  # on n'insiste pas
    assert tel.veilleur.attente == tel.veilleur.intervalle  # Vinted n'est pas dit bloqué


def test_trop_de_vendeurs_la_suite_au_passage_suivant(tel):
    types = ["Veste", "Pull", "Jean", "Polo"]  # peu de chaque, pour garder un prix habituel
    tel.annonces = [annonce(i, i, titre=types[i % 4]) for i in range(1, 13)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 8  # un profil et une page chacune
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 12


def test_voir_les_annonces_saute_les_suspectes(tel):
    tel.profils = {i: {"feedback_count": 0} for i in (1, 3)}
    tel.pages = {i: page(photos=1) for i in (1, 3)}
    tel.annonces = [annonce(i, i, prix=130 + i) for i in range(1, 9)]
    tel.ecrire(claviers.LISTE)
    tel.toucher("Barbour")
    tel.toucher("Voir les autres")
    assert len(alertes(tel)) == 5 and "Il en reste 1" in tel.dernier.texte
    tel.toucher("suivantes")
    assert [t.split("</b>")[0][-1] for t in alertes(tel)] == ["2", "4", "5", "6", "7", "8"]
    assert "2 annonces écartées" in tel.dernier.texte


def test_client_profil_refuse_sans_bloquer_le_catalogue():
    faits = []

    def get(url, **k):
        faits.append(url)
        code = 403 if "/users/" in url else 200
        return SimpleNamespace(status_code=code, headers={}, url=url, text="",
                               json=lambda: {"items": []})
    client = ClientVinted(pause_s=0)
    client.session = SimpleNamespace(get=get)
    for _ in range(2):
        with pytest.raises(ErreurCollecte) as e:
            client.vendeur(7)
        assert type(e.value) is ErreurCollecte
    assert sum("/users/" in u for u in faits) == 2  # un renouvellement de session, puis pause
    assert client.rechercher("Barbour") == []
