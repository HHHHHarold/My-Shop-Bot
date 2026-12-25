"""Le seul chemin d'une annonce : valider, normaliser, dédupliquer, filtrer, coter, décider,
puis enregistrer la décision et l'alerte dans la même transaction. Aucun appel réseau ici."""
import hashlib
import json
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from . import regles
from .config import ConfigRadar
from .cote import Change
from .messages import message_alerte
from .modeles import RANG_CONFIANCE, Annonce, ErreurValidation, Statut, TypeDonnee, valider
from .regles import A_VERIFIER, ALERTE, REJET, AnnonceNorm, Decision, Motif
from .stockage import BaseRadar, en_json, iso, lire_iso, maintenant
from .texte import url_canonique

RANG_VERDICT = {REJET: 0, A_VERIFIER: 1, ALERTE: 2}

# Ce que devient l'alerte, en clair (colonne « envoi » d'un passage).
ENVOIS = {"aucun": "pas d'alerte à envoyer", "file": "alerte mise en file d'envoi",
          "deja": "déjà signalée, pas de nouvel envoi",
          "silencieux": "import historique ou recalcul : aucun envoi",
          "sans_changement": "déjà en alerte avant ce changement, pas de nouvel envoi"}


@dataclass
class Resultat:
    annonce_id: int
    verdict: str
    doublon: bool = False       # annonce déjà connue et inchangée
    envoi: str = "aucun"
    passage_id: int | None = None
    duree_us: int = 0

    @property
    def genre(self) -> str:
        """Famille de mesure : seules les alertes mises en file comptent comme « alerte »."""
        if self.doublon:
            return "doublon"
        if self.verdict == ALERTE:
            return "alerte" if self.envoi == "file" else "alerte_sans_envoi"
        return self.verdict.lower()


def _cles(a: Annonce) -> list[str]:
    cles = [f"id:{a.source}:{a.id_source}"] if a.id_source else []
    return cles + ([f"url:{url_canonique(a.url)}"] if a.url else [])


def _hash(a: Annonce) -> str:
    """Change dès qu'une information change, mais pas pour un simple paramètre de suivi."""
    contenu = a.model_dump(mode="json", exclude={"type", "source", "id_source", "url"})
    contenu["lien"] = url_canonique(a.url) if a.url else ""
    return hashlib.sha256(en_json(contenu).encode()).hexdigest()


def _empreinte(n: AnnonceNorm) -> str:
    prix = n.a.prix.montant
    brut = "|".join((" ".join(sorted(n.texte.split())), n.variante, n.taille,
                     "" if prix is None else f"{prix:.2f}", n.a.devise))
    return hashlib.sha256(brut.encode()).hexdigest()[:32]


def detail(d: Decision) -> dict:
    """Tout ce qu'il faut pour réafficher la décision telle qu'elle a été prise."""
    def lignes(x):
        return [{"poste": y.poste, "montant": y.montant, "statut": y.statut, "origine": y.origine,
                 "original": y.original} for y in x]
    c = d.cote
    return {
        "couts": lignes(d.couts), "sorties": lignes(d.sorties), "cout_connu": d.cout_connu,
        "net": d.net, "rendement_pct": d.rendement_pct,
        "seuils": {} if d.profil is None else {
            "marge_min": d.profil.p.marge_min, "rendement_min_pct": d.profil.p.rendement_min_pct,
            "budget_max": d.profil.p.budget_max},
        "taux": [t.model_dump(mode="json") for t in d.taux],
        "cote": None if c is None else {
            "n": c.n, "mediane": c.mediane, "p25": c.p25, "p75": c.p75, "dispersion": c.dispersion,
            "base": c.base, "debut": c.debut, "fin": c.fin, "exploitable": c.exploitable,
            "affiches": len(c.affiches), "affiche_min": min(c.affiches, default=None),
            "retenus": [{"id": r.c.id, "date": r.c.date, "prix": r.prix, "original": r.c.prix,
                         "devise": r.c.devise, "url": r.c.url, "reference": r.c.reference,
                         "provenance": r.c.provenance} for r in c.retenus],
            "exclus": c.exclus[:200], "exclus_total": len(c.exclus)}}


class Pipeline:
    def __init__(self, base: BaseRadar, config: ConfigRadar, horloge=maintenant):
        self.base, self.config, self.horloge = base, config, horloge

    def recevoir(self, brut: dict | Annonce, *, historique: bool = False,
                 debut_ns: int | None = None) -> Resultat:
        """Formulaire, import et ligne de commande passent tous par ici."""
        debut_ns = debut_ns or time.perf_counter_ns()
        recu = self.horloge()
        annonce = brut if isinstance(brut, Annonce) else valider(Annonce, brut)
        n, cles = AnnonceNorm.de(annonce), _cles(annonce)
        with self.base.transaction() as cx:
            r = self._enregistrer(cx, n, cles, "historique" if historique else "normal", recu)
        r.duree_us = (time.perf_counter_ns() - debut_ns) // 1000  # après le COMMIT
        return r

    def rejouer(self, annonce_id: int) -> Resultat:
        """Recalcule une annonce connue avec les règles, profils et ventes du moment, sans envoi."""
        debut = time.perf_counter_ns()
        with self.base.transaction() as cx:
            ligne = cx.execute("SELECT * FROM annonces WHERE id = ?", (annonce_id,)).fetchone()
            if ligne is None:
                raise ErreurValidation(["annonce inconnue"])
            n = AnnonceNorm.de(self.relire(ligne))
            r = self._decider(cx, n, ligne["id"], ligne["version"], "replay", self.horloge(), None)
        r.duree_us = (time.perf_counter_ns() - debut) // 1000
        return r

    @staticmethod
    def relire(ligne) -> Annonce:
        return Annonce.model_validate({**json.loads(ligne["contenu"]), "type": ligne["type"]})

    def _enregistrer(self, cx, n: AnnonceNorm, cles: list[str], mode: str, recu: datetime) -> Resultat:
        quand = iso(recu)
        connus = {x[0] for x in cx.execute(
            f"SELECT annonce_id FROM identites WHERE cle IN ({','.join('?' * len(cles))})", cles)}
        if len(connus) > 1:
            raise ErreurValidation(["l'identifiant et le lien désignent deux annonces différentes"])
        avant = None
        if connus:
            aid = connus.pop()
            avant = cx.execute("SELECT * FROM annonces WHERE id = ?", (aid,)).fetchone()
            if (avant["type"] == TypeDonnee.SYNTHETIQUE) != (n.a.type == TypeDonnee.SYNTHETIQUE):
                raise ErreurValidation(["une annonce fictive et une vraie ne peuvent pas se remplacer"])
            if n.a.id_source and cx.execute(
                    "SELECT 1 FROM identites WHERE annonce_id = ? AND cle LIKE ? ESCAPE '\\' AND cle != ?",
                    (aid, f"id:{n.a.source.replace('_', chr(92) + '_')}:%", cles[0])).fetchone():
                raise ErreurValidation(["ce lien est déjà connu sous un autre identifiant"])
            cx.executemany("INSERT OR IGNORE INTO identites VALUES (?, ?)", [(c, aid) for c in cles])
            if not n.a.url and (url := self.relire(avant).url):  # ne pas perdre un lien déjà connu
                n = replace(n, a=n.a.model_copy(update={"url": url}))
        a = n.a
        contenu = en_json(a.model_dump(mode="json", exclude={"type"}))
        empreinte_contenu = _hash(a)
        if avant is not None:
            if avant["hash"] == empreinte_contenu:
                cx.execute("UPDATE annonces SET derniere_reception_utc = ? WHERE id = ?", (quand, aid))
                return Resultat(aid, avant["verdict"], doublon=True, passage_id=avant["passage_id"])
            version = avant["version"] + 1
        valeurs = {
            "hash": empreinte_contenu, "titre": a.titre, "source": a.source, "categorie_n": n.categorie,
            "marque_n": n.marque, "modele_n": n.modele, "empreinte": _empreinte(n), "contenu": contenu,
            "publication_utc": iso(a.date_publication) if a.date_publication and
            a.date_publication_fiable else None, "derniere_reception_utc": quand}
        if avant is None:
            version = 1
            valeurs |= {"type": a.type, "version": 1, "premiere_reception_utc": quand}
            aid = cx.execute(f"INSERT INTO annonces ({','.join(valeurs)}) VALUES"
                             f" ({','.join('?' * len(valeurs))})", list(valeurs.values())).lastrowid
            cx.executemany("INSERT INTO identites VALUES (?, ?)", [(c, aid) for c in cles])
        else:
            valeurs["version"] = version
            cx.execute(f"UPDATE annonces SET {','.join(f'{k} = ?' for k in valeurs)} WHERE id = ?",
                       [*valeurs.values(), aid])
        cx.execute("INSERT INTO annonces_versions VALUES (?, ?, ?, ?)", (aid, version, contenu, quand))
        return self._decider(cx, n, aid, version, mode, recu, avant)

    # --- décision, un profil après l'autre
    def _change(self, cx, a: Annonce) -> Change:
        """Un taux de démonstration ne sert jamais à une vraie annonce."""
        return Change([t for t in self.base.taux(cx) if a.type == TypeDonnee.SYNTHETIQUE
                       or not t.source.lower().startswith("fictif")])

    def _evaluer(self, cx, n: AnnonceNorm, recu: datetime) -> list[Decision]:
        change, memoire, decisions, ecarts = self._change(cx, n.a), {}, [], []
        profils = self.base.profils_actifs(cx)
        for p in profils:
            if raison := regles.concerne(n, p):
                ecarts.append(f"{p.p.nom} : {raison}")
                continue

            def comparables(p=p):
                if not (n.marque and n.modele):
                    return []
                cle = (*(tuple(sorted(p.equivalents(c, v))) for c, v in (
                    ("categories", n.categorie), ("marques", n.marque), ("modeles", n.modele))),
                    (recu.date() - timedelta(days=p.p.fenetre_jours)).isoformat())
                if cle not in memoire:
                    memoire[cle] = self.base.candidats(cx, *cle)
                return memoire[cle]
            decisions.append(regles.decider(n, p, comparables, change, recu))
        if not decisions:
            texte = " ; ".join(ecarts[:5]) + (f" ; et {len(ecarts) - 5} autres" if len(ecarts) > 5 else "")
            motif = Motif("HORS_PROFIL", "rejet", f"Aucun profil actif ne vise cet article. {texte}".strip()) \
                if profils else Motif("AUCUN_PROFIL_ACTIF", "rejet", "Aucun profil n'est actif.")
            decisions.append(Decision(None, REJET, [motif]))
        return decisions

    def _marge_reference(self, d: Decision, change: Change, jour) -> int | None:
        """Marge en dix-millièmes de la devise de référence, pour trier sans arrondi gênant."""
        if d.marge is None:
            return None
        marge = change.vers(self.config.devise_reference, d.profil.p.taux_age_max_jours, jour)(
            d.marge, d.profil.p.devise)
        return None if marge is None else int((marge * 10_000).to_integral_value())

    def _decider(self, cx, n: AnnonceNorm, aid: int, version: int, mode: str, recu: datetime,
                 avant) -> Resultat:
        decisions = self._evaluer(cx, n, recu)
        change = self._change(cx, n.a)
        marges = [self._marge_reference(d, change, recu.date()) for d in decisions]

        def rang(i):
            d = decisions[i]
            return (RANG_VERDICT[d.verdict], marges[i] is not None, marges[i] or 0,
                    RANG_CONFIANCE.get(d.confiance, -1), -i)
        i = max(range(len(decisions)), key=rang)
        meilleure = decisions[i]
        verdict = meilleure.verdict

        nature, envoi, motif = self._faut_il_alerter(cx, n.a, aid, verdict, mode, avant)
        passage = cx.execute(
            "INSERT INTO passages (annonce_id, annonce_version, regles_version, verdict, mode, envoi,"
            " recu_utc, decide_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, version, regles.VERSION, verdict, mode, envoi, iso(recu), iso(self.horloge()))).lastrowid
        # La meilleure décision d'abord : c'est celle que l'écran et l'alerte montrent.
        for d in [meilleure] + [x for x in decisions if x is not meilleure]:
            cx.execute(
                "INSERT INTO decisions (passage_id, profil_id, profil_version, verdict, motifs, detail,"
                " confiance, cout, marge, devise) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (passage, d.profil and d.profil.id, d.profil and d.profil.version, d.verdict,
                 en_json([m.__dict__ for m in d.motifs]), en_json(detail(d)), d.confiance,
                 None if d.cout is None else str(d.cout), None if d.marge is None else str(d.marge),
                 d.profil and d.profil.p.devise))
        cx.execute("UPDATE annonces SET verdict = ?, passage_id = ?, marge_ref_e4 = ?, confiance_rang = ?"
                   " WHERE id = ?", (verdict, passage, marges[i],
                                     RANG_CONFIANCE.get(meilleure.confiance, -1), aid))
        if nature:
            self._mettre_en_file(cx, n, aid, passage, nature, motif, meilleure, recu)
        return Resultat(aid, verdict, envoi=envoi, passage_id=passage)

    def _faut_il_alerter(self, cx, a: Annonce, aid: int, verdict: str, mode: str, avant
                         ) -> tuple[str | None, str, str]:
        """Au plus deux alertes par annonce : la première, puis une seule après une baisse de prix."""
        if verdict != ALERTE:
            return None, "aucun", ""
        if mode != "normal":
            return None, "silencieux", ""
        if avant is not None and avant["verdict"] == ALERTE:
            return None, "sans_changement", ""
        envoyees = {x[0] for x in cx.execute("SELECT nature FROM alertes WHERE annonce_id = ?", (aid,))}
        if avant is not None:
            ancien = self.relire(avant).prix
            if (ancien.statut != Statut.INCONNU and a.prix.montant is not None
                    and self.relire(avant).devise == a.devise and a.prix.montant < ancien.montant):
                if "rearmement" in envoyees:
                    return None, "deja", ""
                motif = (f"Prix baissé de {regles.argent(ancien.montant, a.devise)} à "
                         f"{regles.argent(a.prix.montant, a.devise)}")
                return "rearmement", "file", motif
        if envoyees:
            return None, "deja", ""
        return "initiale", "file", "Nouvelle annonce qui passe tous tes critères"

    def _mettre_en_file(self, cx, n: AnnonceNorm, aid: int, passage: int, nature: str, motif: str,
                        d: Decision, recu: datetime):
        jumelles = cx.execute(
            "SELECT id FROM annonces WHERE empreinte = (SELECT empreinte FROM annonces WHERE id = ?)"
            " AND id != ? LIMIT 3", (aid, aid)).fetchall()
        contenu = message_alerte(n.a, d, motif, recu, self.config.domaines, [x[0] for x in jumelles])
        quand = iso(self.horloge())
        alerte = cx.execute(
            "INSERT INTO alertes (cle, annonce_id, passage_id, nature, motif, contenu, cree_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f"annonce:{aid}:{nature}", aid, passage, nature, motif, en_json(contenu), quand)).lastrowid
        # Le délai de réarmement retarde l'envoi, il ne perd pas l'alerte.
        partir, derniere = quand, cx.execute(
            "SELECT MAX(cree_utc) FROM alertes WHERE annonce_id = ? AND id != ?", (aid, alerte)).fetchone()[0]
        if derniere:
            partir = max(quand, iso(lire_iso(derniere) + timedelta(hours=self.config.rearmement_heures)))
        # Une donnée fictive ne quitte jamais l'ordinateur.
        canal = "simulateur" if n.a.type == TypeDonnee.SYNTHETIQUE else self.config.canal
        cx.execute("INSERT INTO envois (alerte_id, canal, prochain_essai_utc, cree_utc)"
                   " VALUES (?, ?, ?, ?)", (alerte, canal, partir, quand))

    def doublons_probables(self, aid: int) -> list[dict]:
        """Même texte, variante, taille et prix sous une autre identité : signalé, jamais fusionné."""
        return [dict(x) for x in self.base.cx.execute(
            "SELECT id, titre, source FROM annonces WHERE id != ? AND empreinte ="
            " (SELECT empreinte FROM annonces WHERE id = ?) LIMIT 10", (aid, aid))]
