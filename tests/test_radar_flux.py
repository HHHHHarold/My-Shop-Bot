"""Cahier des charges, partie 6 : doublons, alertes uniques, reprise, import, export, page locale."""
import csv
import io
import json
import multiprocessing
import re
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient
from outils_radar import Radar

from bot import telegram
from bot.claviers import AIDE
from bot.collecte import ClientVinted, CollecteCoupee
from bot.config import Recherche
from bot.conversation import Conversation
from bot.db import Base
from bot.radar import __main__ as commandes
from bot.radar import demo
from bot.radar.export import exporter, proteger
from bot.radar.importation import importer
from bot.radar.mesures import Mesures
from bot.radar.notification import BAIL, Envoi, Simulateur, renvoyer
from bot.radar.web import creer

LIEN = "https://www.vinted.fr/items/123-barbour"


@pytest.fixture
def r(tmp_path):
    x = Radar(tmp_path)
    x.profil()
    x.ventes([100] * 8)
    return x


class Canal:
    """Un faux canal qui répond ce qu'on lui dit."""
    nom, rejouable, par_minute = "simulateur", False, None

    def __init__(self, *reponses):
        self.reponses, self.recus = list(reponses), []

    def envoyer(self, cle, texte, lien):
        self.recus.append((cle, texte, lien))
        x = self.reponses.pop(0) if self.reponses else Envoi("ok")
        if isinstance(x, BaseException):
            raise x
        return x


def etat(r):
    return dict(r.base.cx.execute("SELECT etat, ambigu, tentatives, erreur FROM envois").fetchone())


# --- une seule alerte
def test_reimport_suivi_deux_profils_redemarrage(r):
    r.profil("Bedale, plus large", budget_max="200")
    assert r.recevoir("123", source="vinted", url=LIEN).envoi == "file"
    assert r.recevoir("123", source="vinted", url=LIEN).doublon
    r.ouvrir()
    assert r.recevoir("123", source="vinted", url=LIEN + "?utm_source=mail&referrer=x").doublon
    assert r.recevoir("", source="fichier", url="https://vinted.fr/items/123?time=5").doublon
    assert (r.compter("annonces"), r.compter("alertes"), r.compter("envois"), r.compter("decisions")) == (1, 1, 1, 2)


def test_import_concurrent(r):
    sorties, depart = [], threading.Barrier(8)

    def envoyer():
        depart.wait()
        sorties.append(r.recevoir("7").envoi)
    fils = [threading.Thread(target=envoyer) for _ in range(8)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    assert sorted(sorties) == ["aucun"] * 7 + ["file"] and r.compter("alertes") == 1


def _autre_programme(dossier, depart):
    x = Radar(dossier)
    depart.wait()
    for i in range(10):
        x.recevoir(str(i))


def test_deux_programmes_en_meme_temps(r, tmp_path):
    contexte = multiprocessing.get_context("spawn")
    depart = contexte.Barrier(2)
    programmes = [contexte.Process(target=_autre_programme, args=(tmp_path, depart)) for _ in range(2)]
    [p.start() for p in programmes]
    [p.join(60) for p in programmes]
    assert [p.exitcode for p in programmes] == [0, 0]
    assert r.compter("annonces") == r.compter("alertes") == r.compter("envois") == 10


def test_baisse_de_prix_rearme_une_seule_fois(r):
    assert r.recevoir(prix=80).verdict == "REJET"
    x = r.recevoir(prix=50)
    assert (x.verdict, x.envoi) == ("ALERTE", "file")
    nature, motif = r.base.cx.execute("SELECT nature, motif FROM alertes").fetchone()
    assert nature == "rearmement" and motif == "Prix baissé de 80,00 € à 50,00 €"
    assert r.recevoir(prix=45).envoi == "sans_changement"
    r.recevoir(prix=80)
    assert r.recevoir(prix=50).envoi == "deja"
    assert r.compter("alertes") == 1


def test_rearmement_retarde_sans_etre_perdu(r):
    r.recevoir(prix=50)
    r.recevoir(prix=80)
    assert r.recevoir(prix=50).envoi == "file" and r.compter("alertes") == 2
    canal = Canal()
    r.facteur(canal).vider()
    assert len(canal.recus) == 1  # le délai de 24 h court encore
    r.decalage = timedelta(hours=24, minutes=1)
    r.facteur(canal).vider()
    assert len(canal.recus) == 2


def test_historique_replay_et_profil_modifie_silencieux(r):
    assert r.recevoir("1", historique=True).envoi == "silencieux"
    assert r.recevoir("2", prix=60).verdict == "REJET"  # marge 20
    r.profil("Large", marge_min="20")
    assert r.recevoir("2", prix=60).doublon  # la renvoyer telle quelle n'alerte pas non plus
    x = r.pipeline.rejouer(2)
    assert (x.verdict, x.envoi) == ("ALERTE", "silencieux")
    assert r.compter("alertes") == r.compter("envois") == 0


def test_doublon_probable_signale_jamais_fusionne(r):
    r.recevoir("1")
    r.recevoir("2")
    r.recevoir("3", prix=49)  # même titre, autre prix : pas un doublon probable
    assert r.compter("annonces") == 3
    assert [x["id"] for x in r.pipeline.doublons_probables(1)] == [2]
    texte = json.loads(r.base.cx.execute("SELECT contenu FROM alertes WHERE annonce_id = 2").fetchone()[0])["texte"]
    assert "doublon probable de l'annonce n° 1" in texte


def test_echec_avant_le_commit_ne_laisse_rien(r, monkeypatch):
    monkeypatch.setattr(r.pipeline, "_mettre_en_file", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        r.recevoir()
    assert [r.compter(t) for t in ("annonces", "passages", "decisions", "alertes")] == [0] * 4


# --- file d'envoi
def test_contenu_d_une_alerte_et_reprise_apres_commit(r):
    r.recevoir("123", source="vinted", url=LIEN)
    r.ouvrir()  # arrêt entre le COMMIT et l'envoi
    canal = Canal()
    assert r.facteur(canal).vider() == 1 and r.facteur(canal).vider() == 0
    cle, texte, lien = canal.recus[0]
    assert cle == "annonce:1:initiale" and lien == LIEN
    for attendu in ("Barbour Bedale marine", "taille M", "Prix 50,00 €", "coût complet 60,00 €",
                    "Marge prudente 30,00 € (50 %)", "Confiance haute, 8 ventes", "Revente prudente 90,00 €"):
        assert attendu in texte
    assert "Publiée" not in texte  # âge inconnu : rien n'est inventé


def test_panne_du_canal_puis_reprise(r):
    r.recevoir()
    canal = Canal(Envoi("reessayer", "coupure"), Envoi("reessayer", "coupure"))
    f = r.facteur(canal)
    assert f.vider() == 1 and etat(r)["etat"] == "retry"
    r.decalage = timedelta(seconds=4)
    assert f.vider() == 0
    r.decalage = timedelta(seconds=6)
    assert f.vider() == 1
    r.decalage = timedelta(seconds=14)
    assert f.vider() == 0  # le délai double
    r.decalage = timedelta(seconds=17)
    assert f.vider() == 1 and etat(r) == {"etat": "sent", "ambigu": 0, "tentatives": 3, "erreur": ""}


def test_reessais_bornes(r):
    r.recevoir()
    canal = Canal(*[Envoi("reessayer")] * 50)
    for i in range(20):
        r.decalage = timedelta(hours=i)
        r.facteur(canal).vider()
    assert len(canal.recus) == 5 and etat(r)["etat"] == "failed"


@pytest.mark.parametrize("panne", [Envoi("ambigu", "coupure après l'envoi"), RuntimeError("jeton 123:SECRET")])
def test_envoi_ambigu_jamais_rejoue_seul(r, panne):
    r.recevoir()
    canal = Canal(panne)
    for i in range(5):
        r.decalage = timedelta(hours=i)
        r.facteur(canal).vider()
    assert len(canal.recus) == 1 and etat(r)["etat"] == "failed" and etat(r)["ambigu"] == 1
    assert "SECRET" not in etat(r)["erreur"]
    assert renvoyer(r.base, 1) and r.facteur(canal).vider() == 1 and etat(r)["etat"] == "sent"


@pytest.mark.parametrize("rejouable, attendu", [(False, ("failed", 1)), (True, ("sent", 0))])
def test_arret_brutal_pendant_l_envoi(r, rejouable, attendu):
    r.recevoir()
    canal = Canal(KeyboardInterrupt()) if not rejouable else Simulateur(r.base)
    if rejouable:
        canal.envoyer("annonce:1:initiale", "déjà remis", "")
        r.facteur(canal)._prendre()
    else:
        with pytest.raises(KeyboardInterrupt):
            r.facteur(canal).vider()
    r.ouvrir()
    r.decalage = BAIL + timedelta(seconds=1)
    if rejouable:
        canal.base = r.base
    r.facteur(canal).vider()
    assert (etat(r)["etat"], etat(r)["ambigu"]) == attendu
    assert r.compter("messages_simules") == int(rejouable)


def test_limite_de_debit(r):
    for i in range(3):
        r.recevoir(str(i))
    canal = Canal()
    canal.par_minute = 20
    f = r.facteur(canal)
    assert f.vider() == 1
    r.decalage = timedelta(seconds=3.5)
    assert f.vider() == 1


def test_donnee_fictive_jamais_envoyee_sur_telegram(tmp_path):
    r = Radar(tmp_path, telegram_actif=True)
    r.profil()
    r.ventes([100] * 8, type="synthetique")
    r.ventes([100] * 8, "R")
    r.recevoir("1", type="synthetique")
    r.recevoir("2")
    assert [x[0] for x in r.base.cx.execute("SELECT canal FROM envois ORDER BY id")] == ["simulateur", "telegram"]


@pytest.mark.parametrize("reponse, attendu", [
    ((200, {"ok": True}), "ok"), ((429, {"parameters": {"retry_after": 7}}), "reessayer"),
    ((403, {}), "refus"), ((502, {}), "ambigu"), ((200, {}), "ambigu"),
    (requests.exceptions.ReadTimeout("bot123:SECRET"), "ambigu"),
    (requests.exceptions.ConnectionError("RemoteDisconnected bot123:SECRET"), "ambigu"),
    (requests.exceptions.ConnectionError("NewConnectionError"), "reessayer"),
    (requests.exceptions.ConnectTimeout(), "reessayer")])
def test_reponses_de_telegram(monkeypatch, reponse, attendu):
    demandes = []

    def post(url, json, timeout):
        demandes.append(json)
        if isinstance(reponse, Exception):
            raise reponse
        return SimpleNamespace(status_code=reponse[0], json=lambda: reponse[1])
    monkeypatch.setattr(telegram.requests, "post", post)
    etat_, detail, attendre = telegram.envoyer_suivi("123:SECRET", "9", "<b>x</b>")
    assert etat_ == attendu and "SECRET" not in detail and "parse_mode" not in demandes[0]
    assert attendre == (7 if reponse == (429, {"parameters": {"retry_after": 7}}) else 0)


# --- fichiers
CSV = """id_source;titre;categorie;marque;modele;variante;taille;etat;pays;devise;prix;port_entrant;protection;taxes_douane;remise_en_etat;autres_achat;url;vendeur
1;Bedale A;Vestes;Barbour;Bedale;marine;M;Très bon état;FR;EUR;50,00;5;5;n/a;n/a;n/a;;zoe
2;Bedale B;Vestes;Barbour;Bedale;marine;M;Très bon état;FR;ZZZ;50;5;5;n/a;n/a;n/a;;zoe
3;"Bedale
sur deux lignes";Vestes;Barbour;Bedale;marine;M;Très bon état;FR;EUR;50;;0;n/a;n/a;n/a;;zoe
4;Bedale D;Vestes
5;Bedale E;Vestes;Barbour;Bedale;marine;M;Très bon état;FR;EUR;50;5;5;n/a;n/a;n/a;http://vinted.fr/items/5;zoe
1;Bedale A;Vestes;Barbour;Bedale;marine;M;Très bon état;FR;EUR;50,00;5;5;n/a;n/a;n/a;;zoe
"""


def test_import_csv_signale_chaque_ligne_invalide(r):
    x = importer(r.pipeline, "annonces", CSV.encode(), "a.csv")
    assert (x.total, x.acceptees, x.doublons) == (6, 2, 1)
    assert [n for n, _ in x.erreurs] == [3, 6, 7]
    assert "devise" in x.erreurs[0][1] and "colonnes" in x.erreurs[1][1] and "https" in x.erreurs[2][1]
    assert x.verdicts == {"ALERTE": 2, "A_VERIFIER": 1}
    assert "vendeur" in x.avertissement
    assert "zoe" not in "".join(r.base.cx.iterdump())


def test_import_jsonl_et_historique(r):
    lignes = [json.dumps(Radar.brut("1")), "{pas du json", "[1]", '{"titre": NaN}', "",
              json.dumps(Radar.brut("2", prix=49.9))]
    contenu = "\n".join(lignes).encode() + b"\n\xff\xfe"
    x = importer(r.pipeline, "annonces", contenu, "a.jsonl", historique=True)
    assert x.acceptees == 2 and [n for n, _ in x.erreurs] == [2, 3, 4, 7]
    assert r.compter("envois") == 0 and x.verdicts == {"ALERTE": 2}


def test_export_csv(r):
    r.recevoir("1", titre='=HYPERLINK("http://x")', source="test")
    r.recevoir("2", prix=80)
    lignes = list(csv.DictReader(io.StringIO("".join(exporter(r.base)).lstrip("\ufeff")), delimiter=";"))
    a, b = lignes
    assert a["titre"].startswith("'=") and a["verdict"] == "ALERTE" and "BONNE_AFFAIRE" in a["motifs"]
    assert (a["cout_complet"], a["revente_nette"], a["marge"], a["rendement_pct"]) == ("60", "90", "30", "50")
    assert a["comparables_retenus"].split() == [f"V{i}" for i in range(8)] and a["provenance"] == "test"
    assert b["verdict"] == "REJET" and b["marge"] == "0" and "MARGE_INSUFFISANTE" in b["motifs"]
    for x in ("+1", "-1", "@x", " =1", "\t=1", "＝1"):
        assert proteger(x).startswith("'")


# --- démo et page locale
def test_demo_hors_ligne(tmp_path, capsys, hors_ligne):
    for _ in range(2):  # la relancer ne crée ni doublon ni nouvelle alerte
        assert commandes.main(["--base", str(tmp_path / "demo.db"), "demo"]) == 0
        texte = capsys.readouterr().out
        assert texte.count("ALERTE  ") == 2 and "À VÉRIFIER  " in texte and "REJET  " in texte
        assert len(re.findall(r"\| \[DONNÉE FICTIVE\]", texte)) == 3
    assert hors_ligne == []


@pytest.fixture
def page(tmp_path):
    x = Radar(tmp_path)
    app = creer(x.config, recherches=lambda: [Recherche("veste Barbour", ["M"], 80, "Très bon état", id=4)])
    client = TestClient(app, base_url="http://127.0.0.1:8321")
    demo.charger(x.base, x.config)
    client.radar = x
    return client


def test_page_locale(page):
    for adresse in ("/", "/radar/a-verifier", "/radar/rejets", "/annonces/1", "/ajouter", "/importer", "/importer/1",
                    "/profils", "/profils/nouveau", "/profils/barbour-bedale-marine", "/ventes", "/envois", "/mesures"):
        rep = page.get(adresse)
        assert rep.status_code == 200, adresse
        assert "default-src 'none'" in rep.headers["content-security-policy"] and "<script" not in rep.text
        assert not re.search(r'(src|href)="(https?:)?//(?!exemple)', rep.text), adresse
    brouillon = page.get("/profils/nouveau?recherche=4").text
    assert 'value="Barbour"' in brouillon and 'value="80.00"' in brouillon


def test_vraie_fiche_ouvrable_et_texte_echappe(page):
    f = {"url": LIEN, "titre": "<script>alert(1)</script>", "categorie": "Vestes", "marque": "Barbour",
         "prix": "50", "devise": "EUR", "pays": "FR"}
    rep = page.post("/ajouter", data=f)
    assert rep.status_code == 200 and "&lt;script&gt;" in rep.text and "<script>" not in rep.text
    assert f'href="{LIEN}" target="_blank" rel="noopener noreferrer">Ouvrir la fiche' in rep.text
    x = page.radar.base.annonces("A_VERIFIER")
    assert json.loads(next(a for a in x if a["source"] == "vinted")["contenu"])["id_source"] == "123"
    assert page.post("/ajouter", data={**f, "url": "javascript:alert(1)"}).status_code == 422
    autre = page.post("/ajouter", data={**f, "url": "https://exemple.com/1"}).text
    assert 'href="https://exemple.com' not in autre and "hors des sites approuvés" in autre


def test_modifier_un_profil_garde_les_anciennes_versions(page):
    base, avant = page.radar.base, page.radar.compter("alertes")
    formulaire = page.get("/profils/levis-501-brut").text
    f = dict(re.findall(r'<input name="([a-z_]+)"[^>]*? value="([^"]*)"', formulaire))
    f |= {"pid": "levis-501-brut", "nom": "Levi's 501 brut", "marque": "Levi's", "categorie": "Pantalons",
          "marge_min": "40", "tailles": "W32 L34", "port_entrant_statut": "estime", "port_entrant_nature": "hypothese",
          "port_sortant_statut": "non_applicable"}
    for p in ("taxes_douane", "remise_en_etat", "autres_achat"):
        f[f"{p}_statut"] = "non_applicable"
    assert page.post("/profils", data=f).status_code == 200
    p = base.profil("levis-501-brut")
    assert p["version"] == 2 and p["profil"].marge_min == 40 and p["actif"] == 1
    page.post("/recalculer")
    assert base.annonce(9)["verdict"] == "REJET" and page.radar.compter("alertes") == avant


def test_suivi_ventes_taux_et_import(page):
    base = page.radar.base
    page.post("/annonces/1/suivi", data={"suivi": "ignore", "retour": "/radar/alertes"})
    assert 1 not in [a["id"] for a in base.annonces("ALERTE")]
    assert page.post("/annonces/1/suivi", data={"suivi": "", "retour": "https://mal.example"}).url.path == "/annonces/1"
    page.post("/ventes/actif", data={"id": "BED-01", "actif": "non"})
    page.post("/annonces/1/recalculer")
    retenus = base.decisions(base.annonce(1)["passage_id"])[0]["detail"]["cote"]["retenus"]
    assert "BED-01" not in [x["id"] for x in retenus]
    assert page.post("/taux", data={"de": "CHF", "vers": "EUR", "taux": "1", "date": "2026-01-01", "source": ""}
                     ).status_code == 422
    rep = page.post("/importer", data={"genre": "annonces"}, files={"fichier": ("mes annonces.csv", CSV)})
    assert "Ligne 3" in rep.text and "3 invalides" in rep.text


def test_page_protegee_des_autres_sites(page):
    f = {"actif": "oui"}
    assert page.post("/profils/levis-501-brut/actif", data=f, headers={"origin": "https://mal.example"}).status_code == 403
    assert page.post("/profils/levis-501-brut/actif", data=f, headers={"origin": "null"}).status_code == 403
    assert page.get("/", headers={"host": "mal.example"}).status_code == 403
    assert page.post("/api/annonces", content="x" * 20, headers={"content-type": "text/plain"}).status_code == 415


def test_tri_des_alertes(r):
    r.recevoir("1", prix=50)
    r.recevoir("2", prix=45)
    r.recevoir("3", prix=50)
    assert [a["id"] for a in r.base.annonces("ALERTE")] == [2, 1, 3]


def test_mesures(r):
    m = Mesures(r.base)
    for i in range(1, 101):
        m.noter("alerte", i * 1000)
    assert m.resume()["alerte"] == {"n": 100, "p50_ms": 50.0, "p95_ms": 95.0, "p99_ms": 99.0, "max_ms": 100.0}


# --- dans le bot existant
def test_lecture_de_vinted_coupee_par_defaut(tmp_path):
    base = Base(str(tmp_path / "t.db"))
    conv = Conversation(base)
    client = ClientVinted(pause_s=0, autorisee=base.collecte_active)
    client.session = None  # la moindre requête planterait
    with pytest.raises(CollecteCoupee):
        client.rechercher("Barbour")
    rep = conv.repondre("/cherche Barbour Beaufort max 80")
    assert conv.demande is None and "coupée" in rep.texte and len(base.recherches()) == 1
    assert conv.repondre("/maintenant").texte.count("coupée") == 1 and conv.demande is None
    assert "Lecture de Vinted : coupée" in str(conv.repondre(AIDE).clavier)
    assert "active" in conv.appuyer("m:collecte_oui").texte and base.collecte_active()
    conv.repondre("/maintenant")
    assert conv.demande
    conv.appuyer("m:collecte_non")
    assert not base.collecte_active()


def test_lien_colle_dans_telegram(tmp_path):
    conv = Conversation(Base(str(tmp_path / "t.db")), radar=lambda: "résumé")
    rep = conv.repondre(f"regarde {LIEN}")
    assert "/ajouter" in rep.texte and conv.demande is None
    assert conv.appuyer("m:radar").texte == "résumé"


def test_resume_pour_telegram(r, monkeypatch):
    from bot.radar import resume
    r.recevoir("1", titre="<b>Bedale</b>", url=LIEN)
    r.recevoir("2", prix=80)
    monkeypatch.setattr(resume, "charger", lambda: r.config)
    texte = resume.resumer_radar()
    assert "Alertes : 1 · À vérifier : 0 · Rejets : 1" in texte and "marge prudente 30,00 €" in texte
    assert f'<a href="{LIEN}">&lt;b&gt;Bedale' in texte


