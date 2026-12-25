"""Page locale du radar : http://127.0.0.1:8321, visible de cet ordinateur seulement.

Pas de JavaScript, aucun fichier chargé depuis internet, tous les textes importés échappés.
"""
import json
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from ..config import Recherche
from ..requete import comprendre
from ..scoring import ORDRE_ETATS
from . import cote
from .config import ConfigRadar
from .export import exporter
from .importation import TAILLE_MAX, importer, preparer_annonce, preparer_comparable
from .messages import age
from .mesures import Mesures
from .modeles import (DEVISES, LIBELLES, POSTES_ENTREE, POSTES_SORTIE, Comparable, ErreurValidation, Preuve,
                      Profil, Taux, TypeDonnee, valider)
from .notification import renvoyer
from .pipeline import ENVOIS, Pipeline
from .regles import argent, nombre
from .stockage import BaseRadar, lire_iso, maintenant
from .texte import domaine_approuve

DOSSIER = Path(__file__).parent
ONGLETS = {"alertes": ("ALERTE", "Alertes"), "a-verifier": ("A_VERIFIER", "À vérifier"),
           "rejets": ("REJET", "Rejets")}
VERDICTS = {"ALERTE": "Alerte", "A_VERIFIER": "À vérifier", "REJET": "Rejet"}
SUIVIS = {"vu": "Vu", "ignore": "Ignoré", "achete": "Acheté"}
ETATS = {"neuf_etiquette": "Neuf avec étiquette", "neuf": "Neuf sans étiquette",
         "tres_bon": "Très bon état", "bon": "Bon état", "satisfaisant": "Satisfaisant",
         "inconnu": "Inconnu"}
PREUVES = {"signature": "Signature", "cachet_atelier": "Cachet de l'atelier", "certificat": "Certificat",
           "facture": "Facture", "etiquette": "Étiquette", "attribue_a": "« Attribué à »",
           "dans_le_gout_de": "« Dans le goût de »", "aucune": "Aucune", "inconnue": "Inconnue"}
BASES = {"convenu": "Prix convenu entre particuliers", "marteau": "Prix au marteau, sans frais",
         "frais_inclus": "Frais acheteur inclus", "inconnue": "Inconnue"}
STATUTS = {"": "Connu si rempli, sinon inconnu", "estime": "Estimé", "non_applicable": "Ne s'applique pas",
           "inclus": "Déjà dans le prix"}
LISTES = ("alias_categorie", "alias_marque", "alias_modele", "alias_variante", "tailles", "pays",
          "mots_requis", "exclusions")


class Entree:
    """Première étape de toute requête : chronomètre, origine et taille."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        scope.setdefault("state", {})["debut_ns"] = time.perf_counter_ns()
        entetes = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if probleme := self._probleme(scope["method"], entetes):
            return await HTMLResponse(probleme[1], probleme[0])(scope, receive, send)

        async def envoyer(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *ENTETES]
            await send(message)
        await self.app(scope, receive, envoyer)

    @staticmethod
    def _probleme(methode: str, entetes: dict) -> tuple[int, str] | None:
        # Un site malveillant ouvert dans ton navigateur ne doit pas pouvoir piloter cette page.
        hote = entetes.get("host", "")
        if urlsplit(f"//{hote}").hostname not in ("127.0.0.1", "localhost"):
            return 403, "Adresse refusée"
        if methode in ("GET", "HEAD"):
            return None
        origine = entetes.get("origin")
        if origine is not None and origine != f"http://{hote}":
            return 403, "Origine refusée"
        if entetes.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return 403, "Origine refusée"
        longueur = entetes.get("content-length", "")
        if not longueur.isdecimal():
            return 411, "Taille de la requête inconnue"
        if int(longueur) > TAILLE_MAX + 100_000:
            return 413, "Fichier trop gros"
        return None


ENTETES = [(b"content-security-policy", b"default-src 'none'; style-src 'self'; form-action 'self'; "
                                        b"base-uri 'none'; frame-ancestors 'none'"),
           (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin"),
           (b"cache-control", b"no-store")]


def profil_depuis_recherche(r: Recherche) -> dict:
    """Une recherche Telegram devient un brouillon de profil : rien n'est à retaper."""
    q = comprendre(r.texte)
    etats = ORDRE_ETATS[:ORDRE_ETATS.index(r.etat_min) + 1] if r.etat_min in ORDRE_ETATS else []
    return {"nom": q.texte, "categorie": q.types[0] if q.types else "", "marque": q.reste,
            "tailles": r.tailles, "budget_max": None if r.prix_max is None else f"{r.prix_max:.2f}",
            "etats": [k for k, v in ETATS.items() if v in etats],
            "exclusions": list(r.filtres.get("mots") or [])}


def _profil_du_formulaire(f) -> dict:
    d = {}
    for nom in Profil.model_fields:
        if nom in LIBELLES:
            m = {k: v for k in ("montant", "pourcentage", "statut", "origine", "nature", "date_bareme")
                 if (v := f.get(f"{nom}_{k}", "").strip())}
            if "statut" not in m and ("montant" in m or "pourcentage" in m):
                m["statut"] = "connu"
            d[nom] = m
        elif nom in ("etats", "preuves_acceptees"):
            d[nom] = f.getlist(nom)
        elif nom in LISTES:
            d[nom] = f.get(nom, "")
        elif (v := f.get(nom)) is not None:
            if v.strip() or nom in ("description", "marque", "modele", "variante", "dimensions"):
                d[nom] = v.strip()
    return d


def creer(config: ConfigRadar, demo: bool = False, recherches=None) -> FastAPI:
    """recherches : fonction qui donne les recherches Telegram, pour en faire des profils."""
    base = BaseRadar(config.base)
    pipeline, mesures = Pipeline(base, config), Mesures(base)

    @asynccontextmanager
    async def vie(app):
        yield
        mesures.vider()

    # Pas de page de documentation : elle chargerait des fichiers depuis internet.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=vie)
    app.add_middleware(Entree)
    app.state.base = base
    app.mount("/statique", StaticFiles(directory=DOSSIER / "statique"))

    env = Environment(loader=FileSystemLoader(DOSSIER / "gabarits"), autoescape=True,
                      trim_blocks=True, lstrip_blocks=True)
    env.filters["argent"] = lambda v, devise="EUR": "?" if v in (None, "") else argent(Decimal(str(v)), devise)
    env.filters["pct"] = lambda v, n=0: "?" if v in (None, "") else nombre(Decimal(str(v)), n) + " %"
    env.filters["quand"] = lambda v: lire_iso(v).astimezone().strftime("%d/%m/%Y à %H:%M") if v else ""
    env.globals |= {
        "demo": demo, "config": config, "ONGLETS": ONGLETS, "VERDICTS": VERDICTS, "SUIVIS": SUIVIS,
        "ETATS": ETATS, "PREUVES": PREUVES, "BASES": BASES, "STATUTS": STATUTS, "LIBELLES": LIBELLES,
        "POSTES_ENTREE": POSTES_ENTREE, "POSTES_SORTIE": POSTES_SORTIE, "CHOIX_DEVISES": {d: d for d in DEVISES},
        "ENVOIS": ENVOIS, "EXCLUSIONS": cote.EXCLUSIONS, "VENTES_MIN": cote.VENTES_MIN,
        "ouvrable": lambda url: bool(url) and domaine_approuve(url, config.domaines)}

    def page(gabarit: str, statut: int = 200, **contexte) -> HTMLResponse:
        return HTMLResponse(env.get_template(gabarit).render(compte=base.compter(), **contexte), statut)

    def aller(adresse: str) -> RedirectResponse:
        return RedirectResponse(adresse, 303)

    def carte(ligne: dict) -> dict:
        contenu, decisions = json.loads(ligne["contenu"]), base.decisions(ligne["passage_id"])
        publiee = ligne["publication_utc"]
        return {**ligne, "a": contenu, "d": decisions[0], "decisions": decisions,
                "age": age(lire_iso(publiee), maintenant()) if publiee else None}

    # --- lecture
    @app.get("/")
    def accueil():
        return aller("/radar/alertes")

    @app.get("/radar/{onglet}")
    def radar(onglet: str, ignorees: bool = False):
        if onglet not in ONGLETS:
            return page("message.html", 404, titre="Page inconnue", texte="")
        lignes = base.annonces(ONGLETS[onglet][0], ignorees=ignorees)
        return page("radar.html", onglet=onglet, cartes=[carte(x) for x in lignes], ignorees=ignorees)

    @app.get("/annonces/{aid}")
    def fiche(aid: int):
        ligne = base.annonce(aid)
        if ligne is None:
            return page("message.html", 404, titre="Annonce inconnue", texte="")
        c = carte(ligne)
        passage = dict(base.cx.execute("SELECT * FROM passages WHERE id = ?", (ligne["passage_id"],)).fetchone())
        histoire = [dict(x) for x in base.cx.execute(
            "SELECT * FROM passages WHERE annonce_id = ? ORDER BY id DESC LIMIT 20", (aid,))]
        for x in c["decisions"]:
            exclus = (x["detail"]["cote"] or {}).get("exclus", [])
            x["ecartes"] = {}
            for cid, code in exclus:
                x["ecartes"].setdefault(code, []).append(cid)
        return page("fiche.html", c=c, passage=passage, histoire=histoire,
                    doublons=pipeline.doublons_probables(aid),
                    noms={p["id"]: p["profil"].nom for p in base.profils()})

    @app.get("/export.csv")
    def export(tout: bool = False):
        return StreamingResponse(exporter(base, tout), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": 'attachment; filename="decisions.csv"'})

    @app.get("/mesures")
    def voir_mesures():
        return page("mesures.html", mesures=mesures.resume())

    # --- annonces
    @app.get("/ajouter")
    def formulaire():
        return page("ajouter.html", v={}, erreurs=[], profils=base.profils())

    @app.post("/ajouter")
    async def ajouter(request: Request):
        f = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        f.pop("type", None)

        def travail():
            try:
                r = pipeline.recevoir(preparer_annonce(f, TypeDonnee.MANUEL),
                                      debut_ns=request.state.debut_ns)
            except ErreurValidation as e:
                return page("ajouter.html", 422, v=f, erreurs=e.motifs, profils=base.profils())
            mesures.noter(r.genre, r.duree_us)
            return aller(f"/annonces/{r.annonce_id}")
        return await run_in_threadpool(travail)

    @app.post("/api/annonces")
    async def api(request: Request):
        """Une annonce autorisée en JSON. Même chemin que le formulaire et l'import."""
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"erreurs": ["application/json attendu"]}, 415)
        corps = await request.body()

        def travail():
            debut = request.state.debut_ns
            try:
                brut = json.loads(corps, parse_float=str) if len(corps) <= 64 * 1024 else None
                if not isinstance(brut, dict):
                    raise ErreurValidation(["objet JSON attendu, 64 Ko au plus"])
                r = pipeline.recevoir(preparer_annonce(brut, TypeDonnee.IMPORT), debut_ns=debut)
            except (ValueError, RecursionError) as e:  # ErreurValidation est une ValueError
                duree = (time.perf_counter_ns() - debut) // 1000
                mesures.noter("invalide", duree)
                motifs = e.motifs if isinstance(e, ErreurValidation) else ["JSON invalide"]
                return JSONResponse({"erreurs": motifs, "genre": "invalide", "duree_us": duree}, 422)
            mesures.noter(r.genre, r.duree_us)
            return JSONResponse({"annonce": r.annonce_id, "verdict": r.verdict, "genre": r.genre,
                                 "envoi": r.envoi, "duree_us": r.duree_us})
        return await run_in_threadpool(travail)

    @app.post("/annonces/{aid}/suivi")
    async def suivi(aid: int, request: Request):
        f = await request.form()
        valeur = f.get("suivi", "")
        if valeur not in ("", *SUIVIS):
            return page("message.html", 422, titre="Suivi inconnu", texte="")
        await run_in_threadpool(base.suivre, aid, valeur)
        retour = str(f.get("retour", ""))
        return aller(retour if retour in {f"/radar/{o}" for o in ONGLETS} else f"/annonces/{aid}")

    @app.post("/annonces/{aid}/recalculer")
    def recalculer(aid: int):
        try:
            pipeline.rejouer(aid)
        except ErreurValidation as e:
            return page("message.html", 404, titre="Impossible", texte=str(e))
        return aller(f"/annonces/{aid}")

    @app.post("/recalculer")
    def tout_recalculer():
        ids = [x[0] for x in base.cx.execute("SELECT id FROM annonces ORDER BY id").fetchall()]
        for aid in ids:
            pipeline.rejouer(aid)
        return page("message.html", titre=f"{len(ids)} annonces recalculées",
                    texte="Les décisions sont à jour. Aucune alerte n'a été envoyée.")

    # --- fichiers
    def page_import(statut: int = 200, **contexte):
        anciens = [dict(x) for x in base.cx.execute("SELECT * FROM imports ORDER BY id DESC LIMIT 15")]
        return page("importer.html", statut, anciens=anciens, **contexte)

    @app.get("/importer")
    def voir_import():
        return page_import()

    @app.get("/importer/{iid}")
    def rapport(iid: int):
        x = base.cx.execute("SELECT * FROM imports WHERE id = ?", (iid,)).fetchone()
        if x is None:
            return page("message.html", 404, titre="Import inconnu", texte="")
        erreurs = [dict(e) for e in base.cx.execute(
            "SELECT * FROM imports_erreurs WHERE import_id = ? ORDER BY ligne LIMIT 1000", (iid,))]
        return page_import(rapport=dict(x), erreurs=erreurs)

    @app.post("/importer")
    async def envoyer_fichier(request: Request):
        f = await request.form()
        fichier = f.get("fichier")
        if fichier is None or isinstance(fichier, str) or not fichier.filename:
            return await run_in_threadpool(page_import, 422, probleme="Choisis un fichier.")
        contenu = await fichier.read()

        def travail():
            try:
                r = importer(pipeline, str(f.get("genre", "")), contenu, fichier.filename,
                             historique=f.get("historique") == "oui", mesures=mesures)
            except ErreurValidation as e:
                return page_import(422, probleme=str(e))
            return aller(f"/importer/{r.id}")
        return await run_in_threadpool(travail)

    # --- profils
    @app.get("/profils")
    def profils():
        connues = {p["profil"].nom for p in base.profils()}
        suggestions = [r for r in (recherches() if recherches else [])
                       if comprendre(r.texte).texte not in connues]
        return page("profils.html", profils=base.profils(), recherches=suggestions)

    @app.post("/profils/exemples")
    def exemples():
        from .demo import ajouter_exemples
        ajouter_exemples(base)
        return aller("/profils")

    def editer(v: dict, pid: str = "", erreurs=(), statut: int = 200, version=None):
        return page("profil.html", statut, v=v, pid=pid, erreurs=erreurs, version=version,
                    preuves=[p for p in Preuve if p not in (Preuve.INCONNUE, Preuve.AUCUNE,
                                                            Preuve.ATTRIBUE_A, Preuve.GOUT_DE)])

    @app.get("/profils/nouveau")
    def nouveau(recherche: int = 0):
        r = next((x for x in (recherches() if recherches else []) if x.id == recherche), None)
        vide = Profil.model_construct().model_dump(mode="json", warnings=False)
        return editer({**vide, **(profil_depuis_recherche(r) if r else {})})

    @app.get("/profils/{pid}")
    def profil(pid: str):
        p = base.profil(pid)
        if p is None:
            return page("message.html", 404, titre="Profil inconnu", texte="")
        return editer(p["profil"].model_dump(mode="json"), pid, version=p)

    @app.post("/profils")
    async def garder(request: Request):
        f = await request.form()

        def travail():
            pid, brut = str(f.get("pid", "")), _profil_du_formulaire(f)
            if pid and base.profil(pid) is None:
                return page("message.html", 404, titre="Profil inconnu", texte="")
            try:
                base.garder_profil(valider(Profil, brut), pid or None)
            except ErreurValidation as e:
                v = Profil.model_construct().model_dump(mode="json", warnings=False) | brut
                for nom in LISTES:
                    v[nom] = v[nom].splitlines() if isinstance(v[nom], str) else v[nom]
                return editer(v, pid, e.motifs, 422)
            return aller("/profils")
        return await run_in_threadpool(travail)

    @app.post("/profils/{pid}/actif")
    async def activer(pid: str, request: Request):
        actif = (await request.form()).get("actif") == "oui"
        await run_in_threadpool(base.activer_profil, pid, actif)
        return aller("/profils")

    # --- ventes comparables et taux
    def page_ventes(statut: int = 200, **contexte):
        return page("ventes.html", statut, **{"ventes": base.comparables(), "taux": base.taux(), "v": {},
                                              "erreurs": [], "t": {}, "erreurs_taux": [], "modif": False,
                                              **contexte})

    @app.get("/ventes")
    def ventes(modifier: str = ""):
        x = base.cx.execute("SELECT contenu FROM comparables WHERE id = ?", (modifier,)).fetchone()
        return page_ventes(v=json.loads(x[0]) if x else {}, modif=bool(x))

    @app.post("/ventes")
    async def garder_vente(request: Request):
        f = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}

        def travail():
            avant = base.cx.execute("SELECT type FROM comparables WHERE id = ?", (f.get("id", ""),)).fetchone()
            f["type"] = avant["type"] if avant else "manuel"
            try:
                base.garder_comparable(valider(Comparable, preparer_comparable(f, TypeDonnee.MANUEL)))
            except ErreurValidation as e:
                return page_ventes(422, v=f, erreurs=e.motifs)
            return aller("/ventes")
        return await run_in_threadpool(travail)

    @app.post("/ventes/actif")
    async def activer_vente(request: Request):
        f = await request.form()
        await run_in_threadpool(base.activer_comparable, str(f.get("id", "")), f.get("actif") == "oui")
        return aller("/ventes")

    @app.post("/taux")
    async def garder_taux(request: Request):
        f = {k: v for k, v in (await request.form()).items() if k in Taux.model_fields}

        def travail():
            try:
                base.garder_taux(valider(Taux, f))
            except ErreurValidation as e:
                return page_ventes(422, t=f, erreurs_taux=e.motifs)
            return aller("/ventes#taux")
        return await run_in_threadpool(travail)

    # --- envois
    @app.get("/envois")
    def envois():
        lignes = [{**dict(x), "message": json.loads(x["contenu"])} for x in base.cx.execute(
            "SELECT e.*, a.contenu, a.annonce_id, a.nature, a.motif, n.titre FROM envois e"
            " JOIN alertes a ON a.id = e.alerte_id JOIN annonces n ON n.id = a.annonce_id"
            " ORDER BY e.id DESC LIMIT 100")]
        return page("envois.html", envois=lignes)

    @app.post("/envois/{eid}/renvoyer")
    def reessayer(eid: int):
        renvoyer(base, eid)
        return aller("/envois")

    return app
