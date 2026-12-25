from types import SimpleNamespace

import pytest

from bot import claviers
from bot.collecte import Annonce, ClientVinted, ErreurCollecte
from bot.confiance import Vendeur, juger, lire_profil
from bot.config import Recherche
from test_boutons import Telephone


def annonce(i, vid, prix=50, titre="Veste"):
    return Annonce(i, f"{titre} {i}", "Barbour", "M", "Bon état", prix, prix + 3, "EUR", "u", "p",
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
    t.base.ajouter_recherche(Recherche("Barbour", prix_max=80))
    return t


def alertes(tel):
    return [m.texte for m in tel.ecran.values() if m.photo]


def test_lire_profil():
    assert lire_profil(BONS) == Vendeur(42, 4.8)
    assert lire_profil({"feedback_count": 0, "feedback_reputation": 0}) == Vendeur(0, None)
    assert lire_profil({"positive_feedback_count": 3}) == Vendeur(3, None)
    assert lire_profil({"login": "x"}) is None


@pytest.mark.parametrize("vendeur, prix, marche, suspecte, prudence", [
    (Vendeur(0, None), 50, 100, True, 0),
    (Vendeur(30, 3.2), 50, 100, True, 0),
    (Vendeur(6, 5.0), 20, 100, True, 0),    # prix dérisoire, vendeur peu connu
    (Vendeur(200, 4.9), 20, 100, False, 1),  # même prix, vendeur établi : on prévient
    (Vendeur(2, 5.0), 50, 100, False, 1),
    (Vendeur(42, 4.8), 50, 0, False, 0),
])
def test_juger(vendeur, prix, marche, suspecte, prudence):
    v = juger(vendeur, prix, marche)
    assert (v.suspecte, len(v.prudence)) == (suspecte, prudence)


def test_vendeur_sans_etoile_ecarte_partout(tel):
    tel.profils[7] = {"feedback_count": 0, "feedback_reputation": 0}
    tel.annonces = [annonce(1, 7), annonce(2, 8)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 1 and "⭐ 4,8 · 42 avis" in alertes(tel)[0]
    tel.ecrire(claviers.VERIFIER)
    assert "1 annonce pour toi" in tel.dernier.texte and "1 annonce écartée" in tel.dernier.texte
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
    tel.annonces = [annonce(i, i) for i in range(1, 16)]
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 10
    tel.veilleur.passe_complete()
    assert len(alertes(tel)) == 15


def test_voir_les_annonces_saute_les_suspectes(tel):
    tel.profils = {i: {"feedback_count": 0} for i in (1, 3)}
    tel.annonces = [annonce(i, i, prix=100 + i) for i in range(1, 9)]
    tel.ecrire(claviers.LISTE)
    tel.toucher("Barbour")
    tel.toucher("Voir les annonces")
    assert len(alertes(tel)) == 5 and "encore 1" in tel.dernier.texte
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
