from bot.collecte import Annonce
from bot.conversation import Conversation, lire_rapide, lire_tailles
from bot.db import Base
from bot.scoring import correspond, decider, etat_suffisant

REGLAGES = {"frais_port_estimes": 5.0, "remise_offre": 0.15, "seuil_remise": 0.30,
            "seuil_marge_revente": 30.0, "min_comparables": 5}


def annonce(i, prix, titre="Veste Beaufort", marque="Barbour", etat="Très bon état"):
    return Annonce(i, titre, marque, "50", etat, prix, prix + 1, "EUR", "u", "", "v")


def test_lire_rapide():
    r = lire_rapide("Barbour Beaufort 50 max 80 pour louise", "Harold")
    assert (r.texte, r.tailles, r.prix_max, r.profil) == ("Barbour Beaufort", ["50"], 80, "Louise")
    r = lire_rapide("Levi's 503 W32/L34", "Harold")
    assert (r.texte, r.tailles, r.prix_max) == ("Levi's 503", ["W32/L34"], None)


def test_lire_tailles():
    assert lire_tailles("M ou L") == ["M", "L"]
    assert lire_tailles("37,5") == ["37.5"]
    assert lire_tailles("toutes") == []


def test_correspond_exige_tous_les_mots():
    assert correspond(annonce(1, 10), "barbour beaufort")
    assert not correspond(annonce(1, 10, titre="Veste Bedale"), "Barbour Beaufort")
    assert correspond(annonce(1, 10, titre="Jean 503", marque="Levi's"), "Levi's 503")
    assert correspond(annonce(1, 10, titre="Pull", marque="Agnès b."), "agnes b")
    works = annonce(1, 10, titre="Cardigan", marque="Universal Works")
    assert correspond(works, "Universal work") and correspond(works, "Universals Works")
    assert not correspond(works, "Universal Workshop")


def test_etat_minimum():
    assert etat_suffisant("Neuf avec étiquette", "Très bon état")
    assert not etat_suffisant("Bon état", "Très bon état")
    assert etat_suffisant("Bon état", "")


def test_decider_avec_prix_max():
    a = annonce(1, 70)
    ev = decider(a, [a], 80, REGLAGES, {})  # pas de comparables : alerte quand même
    assert ev and ev.raisons[0].startswith("sous ton prix max")
    assert decider(annonce(2, 95), [], 80, REGLAGES, {}) is None


def test_dialogue_guide(tmp_path):
    conv = Conversation(Base(str(tmp_path / "t.db")))
    assert "marque" in conv.repondre("/cherche")
    assert "taille" in conv.repondre("Barbour Beaufort").lower()
    assert "prix" in conv.repondre("50").lower()
    assert "état" in conv.repondre("80").lower()
    assert "pour qui" in conv.repondre("2").lower()
    fin = conv.repondre("Harold")
    assert "n° 1" in fin
    r = conv.base.recherches()[0]
    assert (r.texte, r.tailles, r.prix_max, r.etat_min) == ("Barbour Beaufort", ["50"], 80, "Très bon état")
    assert "Barbour Beaufort" in conv.repondre("/liste")
    assert "supprimée" in conv.repondre("/stop 1")
    assert conv.base.recherches() == []


def test_pause(tmp_path):
    conv = Conversation(Base(str(tmp_path / "t.db")))
    conv.repondre("/pause")
    assert conv.base.lire("pause") == "1"
    conv.repondre("/reprise")
    assert conv.base.lire("pause") == "0"
