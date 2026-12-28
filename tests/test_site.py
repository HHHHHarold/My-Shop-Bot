"""Liaison avec le site : aucun appel réseau, le site et Vinted sont simulés."""
from types import SimpleNamespace

import pytest

from bot import serveur
from bot.collecte import Annonce, VintedBloque, VintedInjoignable
from bot.confiance import Vendeur
from bot.config import Recherche
from bot.db import Base
from bot.main import Bilan
from bot.site import ClientSite, Site, en_clair, proches

REGLAGES = {"min_comparables": 5, "seuil_remise": 0.30}


def annonce(i, prix, titre="Veste Beaufort", taille="M", vendeur="v", etat="Très bon état"):
    return Annonce(i, titre, "Barbour", taille, etat, prix, prix + 1, "EUR",
                   f"https://www.vinted.fr/items/{i}", f"https://images1.vinted.net/{i}.jpg",
                   f"{vendeur}{i}", i)


MARCHE = [annonce(i, 100 + i % 3) for i in range(1, 13)]


class FauxVinted:
    def __init__(self, annonces, panne=False):
        self.annonces, self.panne, self.lectures = annonces, panne, []

    def rechercher(self, texte, nombre=48, page=1):
        self.lectures.append((texte, page))
        if self.panne:
            raise VintedBloque("403")
        return self.annonces if page == 1 else []

    def vendeur(self, vid):
        return {"feedback_count": 20, "feedback_reputation": 0.98}

    def page(self, url):
        return ""


class FauxSite:
    def __init__(self, recherches, demandes=(), utilisateurs=None, ignorees=()):
        self.etat = {"recherches": recherches, "demandes": list(demandes),
                     "ignorees": list(ignorees), "utilisateurs": utilisateurs or [
                         {"id": "u1", "pause": False, "anti_arnaques": True,
                          "vendeurs_masques": []}]}
        self.recus, self.muet = [], False

    def echanger(self, **corps):
        if corps == {"leger": True}:
            return {"demandes": self.etat["demandes"]}
        if not corps:
            return self.etat
        if self.muet:
            return None
        self.recus.append(corps)
        return {**self.etat, "refusees": []}


def recherche(**k):
    return {"id": "r1", "utilisateur": "u1", "texte": "Barbour Beaufort", "tailles": ["M"],
            "prix_max": None, "etat_min": "", "plafond": None, "mots_exclus": [],
            "active": True, **k}


def demande(genre, **k):
    return {"id": "d1", "utilisateur": "u1", "genre": genre, "recherche_id": "r1",
            "offre_id": None, "taille": None, **k}


@pytest.fixture
def monter(tmp_path, monkeypatch):
    dits = []
    monkeypatch.setattr(serveur, "dire", lambda c, texte, *a, **k: dits.append(texte))

    def _monter(faux_site, annonces=(), panne=False):
        c = SimpleNamespace(reglages=REGLAGES, etats_bonus={})
        base = Base(str(tmp_path / "t.db"))
        vinted = FauxVinted([*annonces, *MARCHE], panne)
        site = Site(serveur.Veilleur(c, base, vinted), faux_site)
        return SimpleNamespace(site=site, base=base, vinted=vinted, dits=dits)
    return _monter


def test_un_passage_depose_les_bonnes_affaires_sans_toucher_a_telegram(monter):
    fs = FauxSite([recherche()])
    m = monter(fs, [annonce(50, 40), annonce(51, 95)])
    m.site.passer()
    envoi, conclusion = fs.recus
    (offre,) = envoi["offres"]
    assert (offre["vinted_id"], offre["genre"], offre["prix"]) == ("50", "affaire", 40)
    assert offre["prix_habituel"] > 90 and offre["nb_comparables"] >= 5
    assert (offre["vendeur_avis"], round(offre["vendeur_note"], 1)) == (20, 4.9)
    assert offre["photos"] == ["https://images1.vinted.net/50.jpg"]
    assert "_cle" not in offre and conclusion["passage"] and conclusion["vinted_ok"]
    assert m.base.annonce(50) is None and m.dits == []


def test_une_offre_n_est_renvoyee_que_si_elle_change_ou_si_l_envoi_a_echoue(monter):
    fs = FauxSite([recherche()])
    m = monter(fs, [annonce(50, 40)])
    fs.muet = True
    m.site.passer()
    fs.muet = False
    m.site.passer()
    m.site.passer()
    assert [len(e["offres"]) for e in fs.recus] == [1, 0, 0]
    m.vinted.annonces[0] = annonce(50, 35)
    m.site.passer()
    assert [o["prix"] for o in fs.recus[-2]["offres"]] == [35]


def test_les_offres_deja_recues_ne_cachent_pas_les_nouvelles(monter):
    fs = FauxSite([recherche()])
    m = monter(fs, [annonce(50 + i, 40) for i in range(8)])
    m.vinted.annonces += [annonce(200 + i, 100) for i in range(20)]
    m.site.passer()
    m.vinted.annonces.insert(0, annonce(90, 60))  # moins bonne que les 8 premières, mais nouvelle
    m.site.passer()
    assert [o["vinted_id"] for o in fs.recus[-2]["offres"]] == ["90"]


def test_une_offre_revient_si_la_recherche_qui_l_a_trouvee_est_supprimee(monter):
    fs = FauxSite([recherche(), recherche(id="r2")])
    m = monter(fs, [annonce(50, 40)])
    m.site.passer()
    assert [o["recherche_id"] for e in fs.recus for o in e["offres"]] == ["r1"]
    fs.etat["recherches"].pop(0)
    m.site.passer()
    assert [o["recherche_id"] for e in fs.recus for o in e["offres"]] == ["r1", "r2"]


def test_apres_une_coupure_la_surveillance_remonte_plus_loin(monter):
    m = monter(FauxSite([recherche()]))
    m.vinted.rechercher = lambda texte, nombre=48, page=1: (
        m.vinted.lectures.append((texte, page)) or [annonce(1000 * page + i, 100) for i in range(9)])
    m.site.passer()
    m.site.passer()
    pages = lambda: [p for t, p in m.vinted.lectures if t == "Barbour Beaufort"]
    assert pages() == [1, 2, 3, 1]
    m.site._dernier_passage -= 3600
    m.site.passer()
    assert pages()[4:] == [1, 2, 3]


def test_les_choix_de_chacun_restent_a_lui(monter):
    deux = [{"id": u, "pause": False, "anti_arnaques": True,
             "vendeurs_masques": ["v51"] if u == "u1" else []} for u in ("u1", "u2")]
    fs = FauxSite([recherche(), recherche(id="r2", utilisateur="u2")], utilisateurs=deux,
                  ignorees=[{"utilisateur": "u1", "vinted_id": "50", "vendeur": "v50",
                             "titre": "Veste Beaufort"}])
    m = monter(fs, [annonce(50, 40), annonce(51, 41)])
    m.site.passer()
    vues = {(o["recherche_id"], o["vinted_id"]) for o in fs.recus[0]["offres"]}
    assert vues == {("r2", "50"), ("r2", "51")}
    assert len(m.vinted.lectures) == len(set(m.vinted.lectures))  # rien n'est lu deux fois


@pytest.mark.parametrize("regle", [{"plafond": 39}, {"mots_exclus": ["oversize"]},
                                   {"prix_max": 30}, {"etat_min": "Neuf sans étiquette"},
                                   {"active": False}])
def test_les_regles_de_la_recherche_sont_respectees(monter, regle):
    fs = FauxSite([recherche(**regle)])
    monter(fs, [annonce(50, 40, "Veste Beaufort oversize")]).site.passer()
    assert fs.recus[0]["offres"] == []


def test_pause(monter):
    fs = FauxSite([recherche()], utilisateurs=[{"id": "u1", "pause": True}])
    m = monter(fs, [annonce(50, 40)])
    m.site.passer()
    assert fs.recus[0]["offres"] == [] and m.vinted.lectures == []


def test_anti_arnaques_actif_ou_non(monter, monkeypatch):
    monkeypatch.setattr("bot.confiance.lire_profil", lambda d: Vendeur(9, 2.0))
    fs = FauxSite([recherche()])
    m = monter(fs, [annonce(50, 40)])
    m.site.passer()
    assert fs.recus[0]["offres"] == []
    assert fs.recus[0]["ecartees"][0]["raisons"] == ["vendeur très mal noté"]
    fs.etat["utilisateurs"][0]["anti_arnaques"] = False
    m.site.passer()
    assert len(fs.recus[2]["offres"]) == 1 and fs.recus[2]["ecartees"] == []
    assert m.base.ecartees() == []


def test_nouvelle_recherche(monter):
    fs = FauxSite([recherche()], [demande("premiere")])
    monter(fs, [annonce(50, 40)]).site.repondre()
    envoi = fs.recus[-1]
    message = envoi["reponses"][0]["message"]
    assert envoi["reponses"][0]["statut"] == "faite" and "1 bonne affaire" in message
    assert "<" not in message and "Recherche n°" not in message
    assert envoi["bilans"] == [{"recherche_id": "r1", "message": message}]
    # Une seule bonne affaire : on complète avec d'autres annonces, sans les confondre.
    assert {o["genre"] for o in envoi["offres"]} == {"autre"}


def test_le_complement_ne_montre_ni_trop_cher_ni_hors_sujet(monter):
    """Vu en vrai avec « satisfy » : une casquette à - 38 % et un produit d'entretien."""
    fs = FauxSite([recherche(texte="Barbour")], [demande("premiere")])
    monter(fs, [annonce(60, 150), annonce(61, 5, "Produit"), annonce(62, 45, "Casquette"),
                annonce(63, 90)]).site.repondre()
    vus = {o["vinted_id"] for o in fs.recus[-1]["offres"]}
    assert "63" in vus and not {"60", "61"} & vus
    connue = SimpleNamespace(remise=-0.38, bonne_affaire=False)
    bilan = Bilan(Recherche("Barbour"), candidates=[
        (annonce(60, 90), connue), (annonce(61, 5, "Produit"), None),
        (annonce(62, 45, "Casquette"), None)])
    assert [a.id for a, _ in proches(bilan)] == [62]


def test_les_resultats_arrivent_au_fur_et_a_mesure(monter):
    fs = FauxSite([recherche()], [demande("premiere")])
    m = monter(fs, [annonce(50 + i, 40 + i) for i in range(5)])
    m.vinted.annonces += [annonce(200 + i, 100) for i in range(12)]
    m.site.repondre()
    assert [len(e["offres"]) for e in fs.recus] == [0, 0, 2, 2, 1, 0]
    assert fs.recus[0]["bilans"][0]["message"] == "Je lis les annonces sur Vinted."
    assert "5 bonnes affaires à vérifier" in fs.recus[1]["bilans"][0]["message"]
    assert "dont 5 bonnes affaires vérifiées" in fs.recus[-1]["bilans"][0]["message"]
    m.site.passer()  # la surveillance prend la suite sans rien répéter
    assert fs.recus[-1]["offres"] == []


def test_le_demarrage_dit_si_le_site_est_relie(monter, monkeypatch):
    m = monter(FauxSite([]))
    serveur.annoncer_site(None, m.site)
    client = ClientSite("https://site", "cle")
    monkeypatch.setattr("bot.site.requests.post", lambda *a, **k: SimpleNamespace(status_code=401))
    serveur.annoncer_site(None, Site(m.site.veilleur, client))
    assert m.dits[0] == "Le site Ma Veille est relié." and "refuse la clé" in m.dits[1]


def test_autres_annonces_puis_les_suivantes(monter):
    fs = FauxSite([recherche()], [demande("autres")])
    m = monter(fs)
    m.site.repondre()
    premiers = fs.recus[0]["offres"]
    assert len(premiers) == 8 and {o["genre"] for o in premiers} == {"autre"}
    fs.etat["demandes"] = [demande("autres", id="d2")]
    m.site.repondre()
    suivants = fs.recus[1]["offres"]
    assert len(suivants) == 4
    assert not {o["vinted_id"] for o in premiers} & {o["vinted_id"] for o in suivants}
    assert "C'est tout" in fs.recus[1]["reponses"][0]["message"]


def test_autre_taille(monter):
    fs = FauxSite([recherche(texte="Barbour")],
                  [demande("autre_taille", taille="L", marque="Barbour", titre="Veste Beaufort")])
    m = monter(fs, [annonce(50, 40, taille="L"), annonce(51, 40)])
    m.site.repondre()
    (offre,) = fs.recus[0]["offres"]
    assert (offre["vinted_id"], offre["genre"], offre["demande_id"]) == ("50", "autre", "d1")
    assert m.vinted.lectures[0][0] == "veste Barbour"  # marque seule : le type est précisé


def test_verifier_maintenant(monter):
    fs = FauxSite([recherche()], [demande("verifier", recherche_id=None)])
    monter(fs, [annonce(50, 40)]).site.repondre()
    assert fs.recus[0]["reponses"][0]["message"].startswith("1 bonne affaire")
    assert len(fs.recus[0]["offres"]) == 1


def test_vinted_en_panne_on_previent_et_on_n_insiste_pas(monter):
    fs = FauxSite([recherche()], [demande("verifier", recherche_id=None)])
    m = monter(fs, panne=True)
    m.site.passer()
    assert fs.recus[0]["vinted_ok"] is False and fs.recus[0]["passage"] is False
    lectures = len(m.vinted.lectures)
    m.site.repondre()
    assert fs.recus[1]["reponses"][0]["statut"] == "echec"
    assert len(m.vinted.lectures) == lectures


def test_une_coupure_de_reseau_n_arrete_pas_la_veille_des_heures(monter):
    """Vu en vrai : au réveil du Mac, le réseau manquait et le bot refusait ensuite toute demande."""
    fs = FauxSite([recherche()], [demande("verifier", recherche_id=None)])
    m = monter(fs, [annonce(50, 40)])
    lire = m.vinted.rechercher
    m.vinted.rechercher = lambda *a: (_ for _ in ()).throw(VintedInjoignable("réseau"))
    for _ in range(5):
        m.site.passer()
    assert m.site.veilleur.attente <= 60
    m.vinted.rechercher = lire
    m.site.repondre()
    assert fs.recus[-1]["reponses"][0]["statut"] == "faite"


def test_une_reponse_perdue_n_est_pas_recalculee_en_boucle(monter):
    fs = FauxSite([recherche()], [demande("annonces")])
    m = monter(fs, [annonce(50, 40)])
    fs.muet = True
    m.site.repondre()
    lectures = len(m.vinted.lectures)
    m.site.repondre()
    assert len(m.vinted.lectures) == lectures


def test_la_cle_ne_part_qu_en_https():
    with pytest.raises(ValueError):
        ClientSite("http://site", "cle")
    assert serveur.relier_site(SimpleNamespace(), None) is None


def test_en_clair():
    assert en_clair("Recherche n° 7 : <b>rien</b> &amp; plus") == "Rien & plus"


def test_telegram_se_tait_quand_le_site_est_relie(monter):
    fs = FauxSite([recherche()])
    m = monter(fs, [annonce(50, 40)], panne=True)
    c = SimpleNamespace(site_url="https://site", cle_bot="cle")
    serveur.couper_alertes(SimpleNamespace(site_url="", cle_bot=""), m.base)
    assert m.base.lire("pause") != "1"  # sans site, Telegram reste le seul canal
    serveur.couper_alertes(c, m.base)
    m.site.passer()
    m.vinted.panne = False
    m.site.passer()
    assert m.dits == []  # ni la panne ni le retour de Vinted
    assert any(e["offres"] for e in fs.recus)  # mais le site, lui, reçoit ses offres
    m.base.ecrire("pause", "0")  # « Relancer les alertes »
    serveur.couper_alertes(c, m.base)
    assert m.base.lire("pause") == "0"
