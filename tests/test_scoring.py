from bot.collecte import Annonce, convertir, filtrer_tailles
from bot.scoring import evaluer

REGLAGES = {"frais_port_estimes": 5.0, "remise_offre": 0.15, "seuil_remise": 0.30,
            "seuil_marge_revente": 30.0, "min_comparables": 5}


def annonce(i, prix, taille="L", etat="Très bon état"):
    return Annonce(i, f"Pull {i}", "Barbour", taille, etat, prix, prix + 1, "EUR",
                   f"https://x/{i}", "", "vendeur")


def test_bonne_affaire_detectee():
    comp = [annonce(i, 100) for i in range(1, 7)]
    cible = annonce(99, 50)
    ev = evaluer(cible, comp + [cible], REGLAGES, {"Très bon état": 4})
    assert ev.prix_marche == 100
    assert ev.remise == 0.5
    assert ev.marge_revente == 100 - (51 + 5)
    assert ev.offre_conseillee == 42
    assert ev.interessante and len(ev.raisons) == 2


def test_prix_normal_ignore():
    comp = [annonce(i, 100) for i in range(1, 7)]
    ev = evaluer(annonce(99, 95), comp, REGLAGES, {})
    assert not ev.interessante


def test_pas_assez_de_comparables():
    assert evaluer(annonce(99, 10), [annonce(1, 100)], REGLAGES, {}) is None


def test_filtre_tailles():
    a = [annonce(1, 10, "L / 40 / 12"), annonce(2, 10, "XL"), annonce(3, 10, "W32/L34"),
         annonce(4, 10, "W32 | L32"), annonce(5, 10, "37,5")]
    assert [x.id for x in filtrer_tailles(a, ["L"])] == [1]
    assert [x.id for x in filtrer_tailles(a, ["W32/L34"])] == [3]
    assert [x.id for x in filtrer_tailles(a, ["37.5"])] == [5]
    assert len(filtrer_tailles(a, [])) == 5


def test_convertir_formats_de_prix():
    a = convertir({"id": 1, "title": "T", "price": {"amount": "12.5", "currency_code": "EUR"},
                   "total_item_price": {"amount": "13.9"}, "photo": {"url": "p"}}, "www.vinted.fr")
    assert (a.prix, a.prix_total, a.url) == (12.5, 13.9, "https://www.vinted.fr/items/1")
    b = convertir({"id": 2, "price": "8,00", "service_fee": "1.10"}, "www.vinted.fr")
    assert (b.prix, round(b.prix_total, 2)) == (8.0, 9.1)


def test_convertir_format_svc_catalogue():
    item = {"id": 7, "title": "Veste", "price": {"amount": "89.00", "currency_code": "EUR"},
            "total_item_price": {"amount": "94.15"}, "url": "/items/7-veste",
            "item_box": {"first_line": "Barbour", "second_line": "XL · Très bon état"},
            "user": {"login": "x"}}
    a = convertir(item, "www.vinted.fr")
    assert (a.marque, a.taille, a.etat) == ("Barbour", "XL", "Très bon état")
    assert a.url == "https://www.vinted.fr/items/7-veste"
    assert a.prix_total == 94.15
