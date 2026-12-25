import queue
from types import SimpleNamespace

import pytest

from bot import main, serveur
from bot.bilan import bilan_general, premier_bilan
from bot.collecte import Annonce, ErreurCollecte
from bot.config import Recherche
from bot.conversation import Conversation, lire_etat
from bot.db import Base
from bot.main import traiter
from bot.requete import comprendre

DEMANDE = "Cherche teechirt Cardigans Universal Works"


def annonce(i, titre, prix, taille="L", etat="Très bon état", marque="Universal Works"):
    return Annonce(i, titre, marque, taille, etat, prix, prix + 1, "EUR", f"https://x/{i}", "", "v")


class FauxVinted:
    def __init__(self, resultats=None, panne=False):
        self.resultats, self.panne, self.demandes = resultats or {}, panne, []

    def rechercher(self, texte, nombre=48, page=1):
        self.demandes.append(texte)
        if self.panne:
            raise ErreurCollecte("403")
        return self.resultats.get(texte, []) if page == 1 else []


@pytest.fixture
def bot(tmp_path, monkeypatch):
    alertes = []
    monkeypatch.setattr(main, "envoyer", lambda t, c, texte, photo="": alertes.append(texte) or True)
    c = SimpleNamespace(reglages={}, etats_bonus={}, telegram_token="t", telegram_chat_id="1",
                        recherches=[])
    return SimpleNamespace(c=c, base=Base(str(tmp_path / "t.db")), alertes=alertes)


def test_comprendre():
    r = comprendre(DEMANDE)
    assert (r.types, r.reste) == (["t-shirt", "cardigan"], "Universal Works")
    assert [v.texte for v in r.variantes()] == ["t-shirt Universal Works", "cardigan Universal Works"]
    r = comprendre("je cherche des T shirts et cardigans Universal Works")
    assert (r.types, r.reste) == (["t-shirt", "cardigan"], "Universal Works")


@pytest.mark.parametrize("texte", ["Barbour Beaufort", "Polo Ralph Lauren", "Les Deux", "Levi's 503",
                                   "Jean Paul Gaultier", "Sézane Nina", "Agnès b.", "Patagonia"])
def test_les_marques_restent_intactes(texte):
    r = comprendre(texte)
    assert (r.types, r.reste) == ([], texte)


def test_lire_etat():
    assert lire_etat("1 eg 2") == lire_etat("2") == lire_etat("très bon état") == "Très bon état"
    assert lire_etat("1") == "Neuf sans étiquette"
    assert lire_etat("bon") == "Bon état"
    assert lire_etat("4") == ""
    assert lire_etat("euh") is None


def test_la_recherche_de_la_capture_donne_des_annonces(bot):
    conv = Conversation(bot.base)
    for m in ("/cherche", DEMANDE, "L", "Aucun", "1 eg 2", "Harold"):
        fin = conv.repondre(m)
    assert "t-shirt ou cardigan Universal Works" in fin and "très bon état minimum" in fin
    vinted = FauxVinted({
        "t-shirt Universal Works": [annonce(i, "Tee shirt rayé", 30) for i in range(1, 8)],
        "cardigan Universal Works": [annonce(i, "Cardigan laine", 100) for i in range(11, 18)]
        + [annonce(20, "Gilet laine", 50), annonce(21, "Cardigan", 20, taille="M")],
    })
    b = traiter(bot.c, bot.base, vinted, conv.nouvelle, pages=3)
    # Seul le gilet à 50 € est bradé ; les t-shirts ne sont pas comparés aux cardigans.
    assert len(b.candidates) == 15 and b.envoyees == 1 and "Gilet laine" in bot.alertes[0]
    message = premier_bilan(b)
    assert "15 annonces" in message and "Les 3 meilleures" in message
    assert message.index("Gilet laine") < message.index("Tee shirt")
    assert traiter(bot.c, bot.base, vinted, conv.nouvelle).envoyees == 0  # pas de doublon


def test_annonce_ecartee_reste_disponible_pour_une_autre_recherche(bot):
    vinted = FauxVinted({"Universal Works": [annonce(1, "Veste", 90)]})
    assert traiter(bot.c, bot.base, vinted, Recherche("Universal Works", prix_max=50)).envoyees == 0
    assert traiter(bot.c, bot.base, vinted, Recherche("Universal Works", prix_max=95)).envoyees == 1


def test_bilan_explique_chaque_absence(bot):
    def message(resultats=None, panne=False, **k):
        r = Recherche("Universal Works", id=4, **k)
        return premier_bilan(traiter(bot.c, bot.base, FauxVinted(
            {"Universal Works": resultats or []}, panne), r))

    assert "Vinted ne me répond pas" in message(panne=True)
    assert "orthographe" in message([annonce(1, "Pull", 10, marque="Zara")])
    assert "Tailles vues : M" in message([annonce(1, "Pull", 10, taille="M")], tailles=["L"])
    assert "États vus : bon état" in message([annonce(1, "Pull", 10, etat="Bon état")],
                                             etat_min="Très bon état")
    assert "Aucune sous ton prix maximum" in message([annonce(1, "Pull", 90)], prix_max=50)
    assert "vraie bonne affaire" in message([annonce(1, "Pull", 90)])


def test_boucle_repond_aux_demandes(bot, monkeypatch):
    messages = []

    def dire(c, texte):
        messages.append(texte)
        if len(messages) == 2:
            raise SystemExit  # arrête la boucle

    monkeypatch.setattr(serveur, "dire", dire)
    monkeypatch.setattr(serveur, "Base", lambda chemin: bot.base)
    monkeypatch.setattr(serveur, "ClientVinted", lambda *a: FauxVinted(panne=True))
    bot.c.db_path = bot.c.domaine = ""
    r = Recherche("Barbour")
    r.id = bot.base.ajouter_recherche(r)
    bot.base.ecrire("pause", "1")
    demandes = queue.Queue()
    demandes.put(r)
    demandes.put(serveur.MAINTENANT)
    with pytest.raises(SystemExit):
        serveur.boucle_vinted(bot.c, demandes)
    assert "ne me répond pas" in messages[0] and "Vinted ne répond pas" in messages[1]


def test_bilan_general_sans_recherche():
    assert "/cherche" in bilan_general([])
