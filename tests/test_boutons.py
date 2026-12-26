"""Parcours complets avec un faux Telegram et un faux Vinted : on appuie sur les boutons
affichés, comme sur le téléphone."""
import io
import json
import sqlite3
from types import SimpleNamespace

import pytest
from PIL import Image

from bot import claviers, main, serveur
from bot.collecte import Annonce
from bot.config import Recherche
from bot.conversation import MAINTENANT, MISE_A_JOUR, Conversation, VoirAnnonces
from bot.db import Base
from bot.scoring import message_negociation, offres


def annonce(i, titre="Veste Beaufort bleue", prix=60, taille="M", etat="Bon état", vendeur="zoe"):
    return Annonce(i, titre, "Barbour", taille, etat, prix, prix + 3, "EUR",
                   f"https://www.vinted.fr/items/{i}", "https://photo", vendeur)


def jpeg(taille=(300, 400)):
    sortie = io.BytesIO()
    Image.new("RGB", taille, "navy").save(sortie, "JPEG")
    return sortie.getvalue()


class Telephone:
    """Garde les messages comme l'écran, et refuse ce que Telegram refuserait."""

    def __init__(self, tmp_path, monkeypatch):
        self.c = SimpleNamespace(reglages={}, etats_bonus={}, telegram_token="t",
                                 telegram_chat_id="1", recherches=[])
        self.base = Base(str(tmp_path / "t.db"))
        self.base.ecrire("collecte", "1")
        self.conv = Conversation(self.base, mise_a_jour=True)
        self.ecran, self.bulle, self.annonces, self.habituel = {}, None, [], 120
        monkeypatch.setattr(serveur, "appeler", self.appeler)
        monkeypatch.setattr(main, "envoyer", self.envoyer)
        self.veilleur = serveur.Veilleur(self.c, self.base, self)

    def rechercher(self, texte, nombre=48, page=1):
        if nombre == 96:  # lecture d'un prix habituel
            nom = texte.removesuffix(" Barbour")
            return [Annonce(9000 + i, nom, "Barbour", "M", "Bon état", self.habituel, 0, "EUR",
                            "u", "", f"m{i}") for i in range(8)]
        return self.annonces if page == 1 else []

    def page(self, url):
        return ""

    def image(self, url):
        return jpeg()

    def _afficher(self, texte, clavier, photo=False, mid=None):
        for b in sum((clavier or {}).get("inline_keyboard", []), []):
            assert 1 <= len(b.get("callback_data", "x").encode()) <= 64, b
            assert len(b.get("copy_text", {}).get("text", "")) <= 256
        mid = mid or len(self.ecran) + 1
        self.ecran[mid] = SimpleNamespace(id=mid, texte=texte, clavier=clavier or {}, photo=photo)

    def envoyer(self, token, chat, texte, photo="", clavier=None):
        self._afficher(texte, clavier, bool(photo))
        self.derniere_photo = photo
        return True

    def appeler(self, token, methode, reply_markup=None, **d):
        if methode == "sendMessage":
            self._afficher(d["text"], reply_markup)
        elif methode == "answerCallbackQuery":
            self.bulle = d["text"]
        elif methode == "editMessageReplyMarkup":
            self.ecran[d["message_id"]].clavier = reply_markup
        else:
            m = self.ecran[d["message_id"]]
            assert (methode == "editMessageCaption") == m.photo
            self._afficher(d["caption" if m.photo else "text"], reply_markup, m.photo, m.id)
        return {}

    @property
    def dernier(self):
        return self.ecran[max(self.ecran)]

    def boutons(self, m=None):
        return sum((m or self.dernier).clavier.get("inline_keyboard", []), [])

    def _faire(self, maj):
        demande = serveur.recevoir(self.c, self.conv, maj)
        if isinstance(demande, Recherche):
            self.veilleur.premiere_fois(demande)
        elif demande == MAINTENANT:
            self.veilleur.passe_complete(demandee=True)
        elif isinstance(demande, VoirAnnonces):
            self.veilleur.voir_annonces(demande)
        elif demande and demande != MISE_A_JOUR:
            self.veilleur.autre_taille(demande)
        return demande

    def ecrire(self, texte):
        return self._faire({"message": {"chat": {"id": 1}, "text": texte}})

    def toucher(self, texte, m=None):
        m = m or self.dernier
        boutons = self.boutons(m)
        b = next((b for b in boutons if b["text"].removeprefix("✓ ") == texte), None) or \
            next(b for b in boutons if texte in b["text"])
        return self.toucher_data(b["callback_data"], m)

    def toucher_data(self, data, m, chat=1):
        return self._faire({"callback_query": {"id": "x", "data": data, "message": {
            "message_id": m.id, "chat": {"id": chat}, "photo": [1] if m.photo else None}}})


@pytest.fixture
def tel(tmp_path, monkeypatch):
    return Telephone(tmp_path, monkeypatch)


@pytest.fixture
def alerte(tel):
    """Une recherche avec une alerte affichée."""
    tel.base.ajouter_recherche(Recherche("Barbour", tailles=["M"], prix_max=80))
    tel.annonces = [annonce(1)]
    tel.veilleur.passe_complete()
    assert [b["text"] for b in tel.boutons()] == ["Intéressé", "Ignorer", "Moins cher",
                                                 "Autre taille"]
    return tel.dernier


def test_nouvelle_recherche_avec_les_boutons(tel):
    tel.ecrire(claviers.NOUVELLE)
    tel.ecrire("Barbour Beaufort")
    for t in ("M", "L", "M", "S", "Valider : L, S", "80 €", "Très bon état"):
        tel.toucher(t)
    r = tel.base.recherches()[0]
    assert (r.texte, r.tailles, r.prix_max, r.etat_min) == (
        "Barbour Beaufort", ["L", "S"], 80, "Très bon état")
    assert any("Régler" in b["text"] for b in tel.boutons())  # le bilan a suivi


def test_tailles_proposees_selon_l_article():
    assert claviers.categorie("Jean Levi's 503") == "pantalons"
    assert claviers.categorie("Veja baskets") == "chaussures"
    assert claviers.categorie("Barbour", "XL / 42") == "lettres"
    assert claviers.categorie("Barbour", "50") == "chiffres"


def test_ancien_bouton_et_menu_pendant_une_question(tel):
    tel.ecrire(claviers.NOUVELLE)
    tel.ecrire("Barbour")
    vieux = tel.dernier
    tel.ecrire(claviers.LISTE)  # quitter la question sans rien casser
    assert tel.toucher("M", vieux) is None and "plus en cours" in tel.bulle
    assert tel.base.recherches() == []


def test_texte_libre(tel):
    tel.ecrire("Barbour Beaufort 50 max 80")
    tel.toucher("Oui")
    r = tel.base.recherches()[0]
    assert (r.texte, r.tailles, r.prix_max) == ("Barbour Beaufort", ["50"], 80)
    tel.ecrire("Sézane")
    tel.toucher("Oui")
    assert "taille" in tel.dernier.texte


def test_interesse_puis_favoris(tel, alerte):
    tel.toucher("Intéressé")
    copier, ouvrir = tel.boutons()[:2]
    assert "54 €" in copier["copy_text"]["text"] and ouvrir["url"].endswith("/items/1")
    assert "favoris" in tel.boutons(alerte)[0]["text"]
    tel.ecrire(claviers.FAVORIS)
    tel.toucher("1")
    tel.toucher("Retirer")
    tel.ecrire(claviers.FAVORIS)
    assert "Rien pour l'instant" in tel.dernier.texte


def test_moins_cher(tel, alerte):
    tel.toucher("Moins cher")
    assert [b["text"][-4:] for b in tel.boutons()[:3]] == ["54 €", "48 €", "42 €"]


def test_petits_prix_et_titres_longs():
    assert (offres(1), offres(4), offres(60)) == ([], [3], [54, 48, 42])
    assert len(message_negociation("x" * 300, 1000)) <= 256


@pytest.mark.parametrize("touches, ecartees, gardees", [
    (["Juste"], [dict(i=1), dict(i=9)], [dict(i=2, titre="Veste Bedale")]),  # 9 : remise en ligne
    (["Trop cher", "50 €"], [dict(i=2, titre="Pull", prix=55)], [dict(i=3, titre="Pull", prix=50)]),
    (["Pas mon style", "bleue"], [dict(i=2, titre="Parka bleue", vendeur="b")],
     [dict(i=3, titre="Parka verte")]),
    (["Trop usé"], [dict(i=2, titre="Pull")], [dict(i=3, titre="Pull", etat="Très bon état")]),
    (["Ce vendeur"], [dict(i=2, titre="Pull")], [dict(i=3, titre="Pull", vendeur="b")]),
])
def test_ignorer_apprend_et_s_annule(tel, alerte, touches, ecartees, gardees):
    avant = alerte.texte
    for t in ["Ignorer", *touches]:
        tel.toucher(t, tel.ecran[alerte.id])
    assert len(tel.ecran) == 1  # tout se passe dans le même message
    tel.annonces = [annonce(**k) for k in ecartees + gardees]
    b = main.traiter(tel.c, tel.base, tel, tel.base.recherches()[0], alerter=False)
    assert [a.id for a, _ in b.candidates] == [k["i"] for k in gardees]
    tel.toucher("Annuler", tel.ecran[alerte.id])
    assert tel.ecran[alerte.id].texte == avant
    b = main.traiter(tel.c, tel.base, tel, tel.base.recherches()[0], alerter=False)
    assert len(b.candidates) == len(ecartees + gardees)


def photos(tel, depuis=0):
    return [m for m in tel.ecran.values() if m.photo and m.id > depuis]


def test_verifier_montre_les_affaires_deja_envoyees(tel, alerte):
    tel.ecrire(claviers.VERIFIER)
    assert len(photos(tel)) == 2 and "Intéressé" in str(photos(tel)[1].clavier)
    assert "1 bonne affaire sur 1 annonce" in tel.dernier.texte
    # Une nouveauté est envoyée une seule fois, pas répétée parmi les meilleures.
    avant = tel.dernier.id
    tel.annonces = [annonce(1), annonce(2, "Pull", 20)]
    tel.ecrire(claviers.VERIFIER)
    assert ["Pull" in m.texte for m in photos(tel, avant)] == [True, False]
    # Sans demande, rien n'est renvoyé.
    avant = tel.dernier.id
    tel.veilleur.passe_complete()
    assert tel.dernier.id == avant


def test_plus_cher_que_d_habitude_n_est_jamais_propose(tel, alerte):
    """Le cas signalé : sous le prix maximum, mais au-dessus du prix habituel."""
    avant = tel.dernier.id
    tel.annonces, tel.habituel = [annonce(5, "Pull", 70)], 50
    tel.ecrire(claviers.VERIFIER)
    assert photos(tel, avant) == [] and "aucune bonne affaire" in tel.dernier.texte
    tel.toucher("Voir : Barbour")  # seulement si on demande à voir le reste
    assert "40 % de plus que d'habitude" in photos(tel)[-1].texte
    assert "ce ne sont pas de bonnes affaires" in tel.dernier.texte


def test_voir_les_autres_par_lots(tel, alerte):
    tel.annonces = [annonce(1)] + [annonce(i, f"Pull {i}", prix=100 + i) for i in range(10, 17)]
    tel.ecrire(claviers.LISTE)
    tel.toucher("Barbour")
    avant = tel.dernier.id
    tel.toucher("Voir les bonnes affaires")
    assert len(photos(tel, avant)) == 1 and "C'est tout" in tel.dernier.texte
    avant = tel.dernier.id
    tel.toucher("Voir les autres")
    assert len(photos(tel, avant)) == 5 and "Il en reste 2" in tel.dernier.texte
    avant = tel.dernier.id
    tel.toucher("suivantes")
    assert len(photos(tel, avant)) == 2 and "C'est tout" in tel.dernier.texte
    assert "Au-dessus de ton maximum de 80 €" in photos(tel)[-1].texte


def test_annonce_ordinaire_montree_puis_en_baisse(tel, alerte):
    tel.annonces = [annonce(5, "Pull", 95)]
    tel.ecrire(claviers.VERIFIER)
    tel.toucher("Voir : Barbour")
    montree = photos(tel)[-1]
    tel.veilleur.passe_complete()
    tel.toucher("Ignorer", montree)
    tel.toucher("Annuler", tel.ecran[montree.id])
    assert "95 €" in tel.ecran[montree.id].texte  # le texte d'origine est bien remis
    tel.annonces = [annonce(5, "Pull", 70)]
    avant = tel.dernier.id
    tel.veilleur.passe_complete()
    assert len(photos(tel, avant)) == 1


def test_anciens_boutons_a_emoticones(tel):
    tel.ecrire("\U0001f4cb Mes recherches")
    assert "pas encore de recherche" in tel.dernier.texte


def test_autre_taille(tel, alerte):
    tel.annonces = [annonce(1), annonce(2, taille="L"), annonce(3, "Pull", taille="L")]
    tel.toucher("Autre taille")
    tel.toucher("L")
    alertes = [m for m in tel.ecran.values() if m.photo]
    assert len(alertes) == 2 and "taille L" in alertes[1].texte  # le pull n'est pas une veste
    tel.toucher("Surveiller")
    r = tel.base.recherches()[1]
    assert (r.texte, r.tailles, r.prix_max) == ("veste Barbour", ["L"], 80)
    tel.toucher("Surveiller", tel.ecran[max(tel.ecran) - 1])
    assert "déjà" in tel.bulle


def test_autre_taille_ecrite(tel, alerte):
    tel.toucher("Autre taille")
    tel.toucher("W28 à W38")
    assert any(b["text"] == "W32" for b in tel.boutons())
    tel.toucher("Écrire")
    tel.ecrire("37,5")
    assert "Rien en taille 37,5" in tel.dernier.texte and "Tailles vues : M" in tel.dernier.texte


def test_regler_et_supprimer_une_recherche(tel, alerte):
    tel.ecrire(claviers.LISTE)
    tel.toucher("Barbour")
    tel.toucher("Prix")
    tel.ecrire("45")
    assert tel.base.recherches()[0].prix_max == 45
    tel.toucher("Taille")
    tel.toucher("L")
    tel.toucher("Valider")
    assert tel.base.recherches()[0].tailles == ["M", "L"]
    tel.toucher("État")
    tel.toucher("Annuler")
    tel.toucher("Supprimer")
    tel.toucher("Oui")
    assert tel.base.recherches() == []
    tel.toucher("Ignorer", alerte)  # la recherche n'existe plus : rien ne casse
    assert "Ce vendeur" in str(tel.ecran[alerte.id].clavier)
    assert "Trop cher" not in str(tel.ecran[alerte.id].clavier)


def test_boutons_refuses(tel, alerte):
    avant = len(tel.ecran)
    tel.toucher_data("a:non:1", alerte, chat=2)  # une autre conversation
    assert tel.base.annonce(1)["avis"] is None
    for data in ("", "zzz", "a:non:999", "a:rien:1", "a:cher:1:x", "r:voir:99", "q:1:texte:ok"):
        tel.toucher_data(data, alerte)
        assert tel.bulle, data
    assert len(tel.ecran) == avant


def test_mise_a_jour_accuse_reception_avant_de_s_arreter(tmp_path, monkeypatch):
    appels, relance = [], tmp_path / ".relance"

    def appeler(token, methode, delai=20, **d):
        appels.append((methode, d))
        if methode == "getUpdates" and d.get("timeout"):
            return [{"update_id": 7, "callback_query": {"id": "x", "data": "m:maj", "message": {
                "message_id": 1, "chat": {"id": 1}}}}]
        return {}

    c = SimpleNamespace(reglages={}, telegram_token="t", telegram_chat_id="1",
                        db_path=str(tmp_path / "t.db"), domaine="", recherches=[])
    monkeypatch.setattr(serveur, "appeler", appeler)
    monkeypatch.setattr(serveur.cfg, "charger", lambda: c)
    monkeypatch.setattr(serveur, "boucle_vinted", lambda *a: None)
    monkeypatch.setenv("BOT_FICHIER_RELANCE", str(relance))
    monkeypatch.setenv("RADAR", "non")
    serveur.main()
    assert relance.exists()
    assert appels[-1] == ("getUpdates", {"timeout": 0, "offset": 8})


def test_ancienne_base_conservee(tmp_path):
    chemin = str(tmp_path / "vieille.db")
    cx = sqlite3.connect(chemin)
    cx.executescript("""
        CREATE TABLE annonces (id INTEGER PRIMARY KEY, profil TEXT, marque TEXT, titre TEXT,
            taille TEXT, etat TEXT, prix REAL, prix_marche REAL, score REAL, url TEXT,
            envoyee INTEGER NOT NULL DEFAULT 0, vue_le TEXT NOT NULL);
        CREATE TABLE recherches (id INTEGER PRIMARY KEY AUTOINCREMENT, texte TEXT NOT NULL,
            profil TEXT, tailles TEXT, prix_max REAL, etat_min TEXT, cree_le TEXT NOT NULL);
        INSERT INTO annonces (id, titre, envoyee, vue_le) VALUES (5, 'x', 1, 'hier');""")
    cx.execute("INSERT INTO recherches VALUES (3,'Barbour','Moi',?,80,'','hier')",
               (json.dumps(["M"]),))
    cx.commit()
    cx.close()
    base = Base(Base(chemin) and chemin)  # deux ouvertures de suite
    r = base.recherches()[0]
    assert (r.id, r.texte, r.tailles, r.filtres) == (3, "Barbour", ["M"], {})
    assert base.deja_envoyee(5)
