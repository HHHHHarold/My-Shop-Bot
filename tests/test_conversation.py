from bot import claviers
from bot.collecte import Annonce
from bot.conversation import Conversation, lire_rapide, lire_tailles
from bot.db import Base
from bot.scoring import a_signaler, correspond, etat_suffisant, evaluer

REGLAGES = {"frais_port_estimes": 5.0, "remise_offre": 0.15, "seuil_remise": 0.30,
            "seuil_marge_revente": 30.0, "min_comparables": 5}


def annonce(i, prix, titre="Veste Beaufort", marque="Barbour", etat="Très bon état"):
    return Annonce(i, titre, marque, "50", etat, prix, prix + 1, "EUR", "u", "", "v")


def test_lire_rapide():
    r = lire_rapide("Barbour Beaufort 50 max 80")
    assert (r.texte, r.tailles, r.prix_max) == ("Barbour Beaufort", ["50"], 80)
    r = lire_rapide("Levi's 503 W32/L34")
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


def test_une_alerte_est_toujours_une_bonne_affaire():
    def signalee(prix, prix_max=None, habituel=100):
        marche = [annonce(i, habituel) for i in range(10, 20)]
        return a_signaler(evaluer(annonce(1, prix), marche, REGLAGES, {}), prix_max)

    assert signalee(60) and signalee(60, prix_max=80)
    assert not signalee(60, prix_max=50)      # trop cher pour toi
    assert not signalee(79, prix_max=80)      # sous le maximum, mais pas une affaire
    assert not signalee(120, prix_max=200)    # le cas signalé : plus cher que d'habitude
    assert signalee(300, habituel=400)        # 25 % de moins et belle marge de revente
    assert not signalee(350, habituel=400)
    assert not a_signaler(evaluer(annonce(1, 5), [], REGLAGES, {}), 80)  # prix habituel inconnu


def test_dialogue_ecrit(tmp_path):
    conv = Conversation(Base(str(tmp_path / "t.db")))
    conv.base.ecrire("collecte", "1")
    assert "marque" in conv.repondre("/cherche").texte
    assert "taille" in conv.repondre("Barbour Beaufort").texte.lower()
    assert "prix" in conv.repondre("50").texte.lower()
    assert "état" in conv.repondre("80").texte.lower()
    assert "n° 1" in conv.repondre("2").texte
    r = conv.base.recherches()[0]
    assert (r.texte, r.tailles, r.prix_max, r.etat_min) == ("Barbour Beaufort", ["50"], 80, "Très bon état")
    assert conv.demande.id == r.id
    assert "supprimée" in conv.repondre("/stop 1").texte
    assert conv.base.recherches() == []


def test_pause(tmp_path):
    conv = Conversation(Base(str(tmp_path / "t.db")))
    assert claviers.REPRISE in str(conv.repondre(claviers.PAUSE).clavier)
    assert conv.base.lire("pause") == "1"
    assert claviers.PAUSE in str(conv.repondre(claviers.REPRISE).clavier)
    assert conv.base.lire("pause") == "0"
