"""Cahier des charges, partie 6 : calculs, verrous, cote et confiance."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from outils_radar import SANS_OBJET, Radar, connu, dec, estime

from bot.radar.cote import quantile
from bot.radar.modeles import Annonce, Comparable, ErreurValidation, Profil, Taux, valider
from bot.radar.texte import (domaine_approuve, id_vinted, lire_dimensions, normaliser, normaliser_taille,
                             url_canonique)

ENVIRON_100 = [100] * 8  # P25 = 100 exactement


@pytest.fixture
def r(tmp_path):
    x = Radar(tmp_path)
    x.profil()
    x.ventes(ENVIRON_100)
    return x


def test_exemple_du_cahier_des_charges(r):
    x = r.recevoir()
    d = r.decision(x)
    assert x.verdict == "ALERTE"
    assert (dec(d["cout"]), dec(d["detail"]["net"]), dec(d["marge"]), dec(d["detail"]["rendement_pct"])) \
        == (60, 90, 30, 50)
    assert dec(d["detail"]["cote"]["p25"]) == 100


@pytest.mark.parametrize("champs, verdict, code", [
    ({"marge_min": "30"}, "ALERTE", None), ({"marge_min": "30.01"}, "REJET", "MARGE_INSUFFISANTE"),
    ({"rendement_min_pct": "50"}, "ALERTE", None),
    ({"rendement_min_pct": "50.01"}, "REJET", "RENDEMENT_INSUFFISANT"),
    ({"budget_max": "60"}, "ALERTE", None), ({"budget_max": "59.99"}, "REJET", "PLAFOND_DEPASSE")])
def test_bornes_exactes(tmp_path, champs, verdict, code):
    r = Radar(tmp_path)
    r.profil(**champs)
    r.ventes(ENVIRON_100)
    x = r.recevoir()
    assert x.verdict == verdict
    assert code is None or code in r.codes(x)


@pytest.mark.parametrize("prix, verdict", [("55", "ALERTE"), ("55.01", "REJET")])
def test_seuil_par_defaut_de_25_euros(r, prix, verdict):
    assert r.recevoir(prix=prix).verdict == verdict  # marge 25,00 puis 24,99


def test_seuil_teste_avant_l_arrondi(tmp_path):
    r = Radar(tmp_path)
    r.profil(port_sortant={"pourcentage": "10.004", "statut": "connu"}, marge_min="30")
    r.ventes(ENVIRON_100)
    x = r.recevoir()  # marge 29,996 : affichée 30,00, mais sous le seuil
    assert x.verdict == "REJET" and dec(r.decision(x)["marge"]) == Decimal("29.996")


@pytest.mark.parametrize("champs, code", [
    ({"variante": "olive"}, "MAUVAISE_VARIANTE"), ({"modele": "Beaufort"}, "MAUVAIS_MODELE"),
    ({"taille": "L"}, "TAILLE_INCOMPATIBLE"), ({"titre": "Lot de 2 Bedale"}, "LOT"),
    ({"titre": "Bedale réplique"}, "REPLIQUE"), ({"titre": "Bedale pour pièces"}, "POUR_PIECES"),
    ({"prix": connu(500)}, "PLAFOND_DEPASSE")])
def test_verrous_rejetes_avant_la_cote(r, champs, code):
    x = r.recevoir(**champs)
    d = r.decision(x)
    assert x.verdict == "REJET" and code in r.codes(x)
    assert d["detail"]["cote"] is None and all(m["texte"] for m in d["motifs"])


@pytest.mark.parametrize("champs, code", [
    ({"taille": ""}, "TAILLE_INCONNUE"), ({"variante": ""}, "VARIANTE_INCONNUE"),
    ({"modele": ""}, "MODELE_INCONNU"), ({"marque": ""}, "MARQUE_INCONNUE"),
    ({"etat": "inconnu"}, "ETAT_INCONNU"), ({"pays": ""}, "PAYS_INCONNU"),
    ({"port_entrant": {}}, "FRAIS_INCONNUS"), ({"protection": {}}, "FRAIS_INCONNUS"),
    ({"prix": {}}, "PRIX_INCONNU"), ({"preuve_attribution": "attribue_a"}, "ATTRIBUTION_DOUTEUSE"),
    ({"titre": "Veste dans le goût de Barbour"}, "ATTRIBUTION_DOUTEUSE"),
    ({"titre": "Bedale, pas une réplique"}, "MENTION_REPLIQUE")])
def test_inconnu_donne_a_verifier_et_aucune_alerte(r, champs, code):
    x = r.recevoir(**champs)
    assert x.verdict == "A_VERIFIER" and code in r.codes(x)
    assert r.compter("alertes") == r.compter("envois") == 0


def test_zero_confirme_n_est_pas_inconnu(r):
    x = r.recevoir(port_entrant=connu(0), protection=connu("0.00"))
    assert x.verdict == "ALERTE" and dec(r.decision(x)["cout"]) == 50


def test_frais_inclus_jamais_comptes_deux_fois(tmp_path):
    r = Radar(tmp_path)
    r.profil(protection=estime(4))
    r.ventes(ENVIRON_100)
    assert dec(r.decision(r.recevoir("1", protection={"statut": "inclus"}))["cout"]) == 55
    assert dec(r.decision(r.recevoir("2"))["cout"]) == 60  # l'annonce l'emporte sur l'hypothèse


def test_attribution_exigee(tmp_path):
    r = Radar(tmp_path)
    r.profil(preuves_acceptees=["signature"])
    r.ventes(ENVIRON_100, preuve_attribution="signature")
    assert r.recevoir("1").verdict == "A_VERIFIER"
    assert r.recevoir("2", preuve_attribution="signature").verdict == "ALERTE"
    assert r.recevoir("3", preuve_attribution="signature", titre="Dans le goût de Barbour").verdict == "A_VERIFIER"


def test_age_maximum(tmp_path):
    r = Radar(tmp_path)
    r.profil(age_max_heures=24)
    r.ventes(ENVIRON_100)

    def il_y_a(h):
        return (datetime.now(timezone.utc) - timedelta(hours=h)).isoformat()
    assert r.codes(r.recevoir("1")) >= {"DATE_INCONNUE"}
    assert r.recevoir("2", date_publication=il_y_a(2), date_publication_fiable=True).verdict == "ALERTE"
    assert r.recevoir("3", date_publication=il_y_a(2)).verdict == "A_VERIFIER"
    assert r.recevoir("4", date_publication=il_y_a(25), date_publication_fiable=True).verdict == "REJET"


# --- cote et confiance
def test_quantile_lineaire():
    v = [Decimal(x) for x in (10, 20, 30, 40)]
    assert [quantile(v, Decimal(q)) for q in ("0.25", "0.5", "0.75")] == [Decimal("17.5"), 25, Decimal("32.5")]


@pytest.mark.parametrize("n, confiance, verdict", [(8, "haute", "ALERTE"), (7, "moyenne", "ALERTE"),
                                                   (4, "moyenne", "ALERTE"), (3, "faible", "A_VERIFIER")])
def test_confiance_selon_le_nombre_de_ventes(tmp_path, n, confiance, verdict):
    r = Radar(tmp_path)
    r.profil()
    r.ventes([100] * n)
    x = r.recevoir()
    assert (r.decision(x)["confiance"], x.verdict) == (confiance, verdict)


@pytest.mark.parametrize("prix, confiance", [
    ([100] * 3 + [100, 100] + [135] * 4, "haute"),      # P25 100, médiane 100, P75 135 : 35 % pile
    ([100] * 3 + [100, 100] + [136] * 4, "moyenne"),
    ([100] * 3 + [100, 100] + [160] * 4, "moyenne"),    # 60 % pile
    ([100] * 3 + [100, 100] + [161] * 4, "faible")])
def test_confiance_selon_la_dispersion(tmp_path, prix, confiance):
    r = Radar(tmp_path)
    r.profil()
    r.ventes(prix)
    x = r.recevoir()
    assert r.decision(x)["confiance"] == confiance
    assert x.verdict == ("A_VERIFIER" if confiance == "faible" else "ALERTE")


def test_frais_estimes_baissent_la_confiance(tmp_path):
    r = Radar(tmp_path)
    r.profil(port_entrant=connu(5))  # « connu » dans un profil reste une estimation pour l'annonce
    r.ventes(ENVIRON_100)
    x = r.recevoir(port_entrant={})
    assert r.decision(x)["confiance"] == "moyenne" and "FRAIS_ESTIMES" in r.codes(x)
    for i in range(5, 8):
        r.base.activer_comparable(f"V{i}", False)
    y = r.recevoir("2", port_entrant=estime(5))
    assert r.decision(y)["confiance"] == "faible" and y.verdict == "A_VERIFIER"


def test_seules_les_vraies_ventes_semblables_comptent(tmp_path):
    r = Radar(tmp_path)
    r.profil()
    r.ventes([100] * 4)
    r.ventes([90], "AFF", statut="AFFICHE")
    r.ventes([90], "INV", statut="INVENDU")
    r.ventes([90], "MAR", base="marteau")
    r.ventes([90], "INC", base="inconnue")
    r.ventes([100], "DBL", reference="ref V0")
    r.ventes([90], "OLV", variante="olive")
    r.ventes([90], "ETA", etat="bon")
    r.ventes([90], "TAI", taille="L")
    r.ventes([90], "PAY", marche="CH")
    r.ventes([90], "FIC", type="synthetique")
    r.ventes([90], "CHF", devise="CHF")
    r.ventes([90], "VIE", date=(datetime.now(timezone.utc) - timedelta(days=181)).date().isoformat())
    d = r.decision(r.recevoir())
    cote = d["detail"]["cote"]
    assert cote["n"] == 4 and dec(cote["p25"]) == 100 and d["confiance"] == "moyenne"
    assert dict(cote["exclus"]) == {
        "AFF0": "AFFICHE", "INV0": "INVENDU", "MAR0": "BASE_INCOMPATIBLE", "INC0": "BASE_INCOMPATIBLE",
        cote["exclus"][[c for _, c in cote["exclus"]].index("DOUBLON")][0]: "DOUBLON",
        "OLV0": "VARIANTE_DIFFERENTE", "ETA0": "ETAT_DIFFERENT", "TAI0": "TAILLE_DIFFERENTE",
        "PAY0": "MARCHE_DIFFERENT", "FIC0": "DONNEE_FICTIVE", "CHF0": "TAUX_MANQUANT", "VIE0": "HORS_PERIODE"}
    assert cote["affiches"] == 1


def test_marteau_converti_seulement_si_les_frais_sont_connus(tmp_path):
    r = Radar(tmp_path)
    r.profil(base_cote="frais_inclus")
    r.ventes([80] * 4, base="marteau", frais_acheteur_pct="25", methode_frais="barème de la salle")
    r.ventes([80] * 4, "W", base="marteau")
    cote = r.decision(r.recevoir())["detail"]["cote"]
    assert cote["n"] == 4 and dec(cote["p25"]) == 100


def test_change_date_et_source(tmp_path):
    r = Radar(tmp_path)
    r.profil(budget_max="200")
    r.ventes(ENVIRON_100)
    suisse = dict(pays="CH", devise="CHF", taxes_douane=connu(0))
    x = r.recevoir("1", **suisse)
    assert x.verdict == "A_VERIFIER" and "TAUX_MANQUANT" in r.codes(x)
    jour = datetime.now(timezone.utc).date()
    with pytest.raises(ErreurValidation, match="source"):
        valider(Taux, {"de": "CHF", "vers": "EUR", "taux": "1.05", "date": jour, "source": ""})
    vieux = {"de": "CHF", "vers": "EUR", "taux": "1.05", "date": jour - timedelta(days=8), "source": "BCE"}
    r.base.garder_taux(valider(Taux, vieux))
    assert "TAUX_MANQUANT" in r.codes(r.recevoir("2", **suisse))
    r.base.garder_taux(valider(Taux, {**vieux, "date": jour}))
    y = r.recevoir("3", **suisse)
    d = r.decision(y)
    assert y.verdict == "ALERTE" and dec(d["cout"]) == 63
    assert d["detail"]["taux"][0]["source"] == "BCE" and d["detail"]["couts"][0]["original"] == "50,00 CHF"


def test_douane_suisse_jamais_supposee_nulle(tmp_path):
    r = Radar(tmp_path)
    r.profil(taxes_douane=SANS_OBJET)
    r.ventes(ENVIRON_100)
    assert r.recevoir("1", taxes_douane={}).verdict == "ALERTE"
    x = r.recevoir("2", taxes_douane={}, pays="CH")
    assert x.verdict == "A_VERIFIER" and "FRAIS_INCONNUS" in r.codes(x)


def test_dimensions(tmp_path):
    r = Radar(tmp_path)
    r.profil(tailles=[], dimensions="H 25 x D 12 cm")
    r.ventes(ENVIRON_100, taille="", dimensions="H 250 x D 120 mm")
    assert r.recevoir("1", taille="", dimensions="H 26 x Ø 12 cm").verdict == "ALERTE"
    assert r.recevoir("2", taille="", dimensions="H 40 x D 12 cm").verdict == "REJET"
    assert r.recevoir("3", taille="", dimensions="25 x 12").verdict == "A_VERIFIER"


# --- normalisation et validation
def test_normalisation():
    assert normaliser("  SŒUR   Été—N°5 ") == "soeur ete n 5"
    assert normaliser_taille("Taille L") == normaliser_taille("large") == "l"
    assert normaliser_taille("W32/L34") == "w32 l34" and normaliser_taille("37,5") == normaliser_taille("37.5")
    assert lire_dimensions("10 in") == {"c1": Decimal("254.0")}
    assert lire_dimensions("25x12 cm") == {"c1": 250, "c2": 120}
    assert lire_dimensions("grand") is None and lire_dimensions("25 x 12") is None


def test_liens():
    propre = "https://vinted.fr/items/123"
    assert url_canonique("https://www.vinted.fr/items/123-veste?referrer=catalog&utm_source=x#a") == propre
    assert id_vinted("https://www.vinted.fr/items/123-veste") == "123"
    for mauvais in ("http://www.vinted.fr/items/1", "javascript:alert(1)", "https://a@vinted.fr/", "https://",
                    "https://vinted.fr:8443/items/1", "https://vinted .fr/"):
        with pytest.raises(ValueError):
            url_canonique(mauvais)
    domaines = Radar.__init__.__globals__["ConfigRadar"]().domaines
    assert domaine_approuve("https://www.vinted.fr/items/1", domaines)
    for faux in ("https://vinted.fr.exemple.com/items/1", "https://faux-vinted.fr/items/1", "https://x.vinted.fr/"):
        assert not domaine_approuve(faux, domaines)


@pytest.mark.parametrize("champs, attendu", [
    ({"devise": "XXX"}, "devise"), ({"url": "http://vinted.fr/items/1"}, "https"),
    ({"prix": connu("-5")}, "montant"), ({"prix": connu("NaN")}, "montant"), ({"prix": connu("1e3")}, "montant"),
    ({"prix": connu("1.234,50")}, "montant"), ({"etat": "génial"}, "inconnue"), ({"titre": "x" * 301}, "trop long"),
    ({"titre": "a\x00b"}, "contrôle"), ({"id_source": ""}, "identifiant"), ({"vendeur": "zoe"}, "inconnu"),
    ({"port_entrant": {"montant": "5", "statut": "estime"}}, "estimé"),
    ({"port_entrant": {"montant": "5", "statut": "estime", "nature": "bareme", "origine": "La Poste"}}, "daté"),
    ({"date_publication": "2026-01-01T10:00:00"}, "fuseau"),
    ({"date_publication": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}, "futur")])
def test_annonces_invalides(champs, attendu):
    with pytest.raises(ErreurValidation, match=attendu):
        valider(Annonce, Radar.brut(**champs))


def test_vente_future_et_profil_incoherent():
    demain = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
    vente = {"id": "x", "type": "import", "reference": "r", "date": demain, "statut": "VENDU", "marche": "FR",
             "devise": "EUR", "prix": "10", "provenance": "t", "categorie": "Vestes"}
    with pytest.raises(ErreurValidation, match="futur"):
        valider(Comparable, vente)
    for champs in ({"confiance_min": "faible"}, {"commissions": {"montant": "1", "pourcentage": "1", "statut": "connu"}},
                   {"preuves_acceptees": ["dans_le_gout_de"]}, {"dimensions": "grand"}):
        with pytest.raises(ErreurValidation):
            valider(Profil, {"nom": "a", "categorie": "b", **champs})
