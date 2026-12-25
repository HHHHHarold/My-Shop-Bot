"""Export CSV des décisions, lisible par un tableur, sans formule exécutable."""
import csv
import io
import json

from .stockage import BaseRadar

COLONNES = ["annonce", "source", "id_source", "type_donnee", "titre", "url", "version_annonce", "profil",
            "version_profil", "version_regles", "mode", "verdict", "motifs", "explications", "devise",
            "cout_complet", "revente_nette", "marge", "rendement_pct", "confiance", "ventes_retenues",
            "mediane", "p25", "p75", "base_prix", "comparables_retenus", "comparables_exclus",
            "provenance", "taux_utilises", "suivi", "recu_utc", "decide_utc"]


def proteger(v) -> str:
    """Un tableur exécute ce qui commence par = + - @ : une apostrophe en fait du texte."""
    texte = "" if v is None else str(v)
    debut = texte.lstrip(" \t\r\n\u00a0\ufeff")
    if texte[:1] in ("\t", "\r", "\n") or debut[:1] in ("=", "+", "-", "@", "＝", "＋", "－", "＠"):
        return "'" + texte
    return texte


def _nombre(v) -> str:
    """Nos propres nombres : pas d'apostrophe, un « -5 » reste un nombre."""
    return "" if v is None else format(round(float(v), 4), "f").rstrip("0").rstrip(".") or "0"


def exporter(base: BaseRadar, tout: bool = False):
    """Produit le fichier ligne par ligne. tout=True : aussi les anciennes décisions."""
    def ecrire(ligne):
        tampon = io.StringIO()
        csv.writer(tampon, delimiter=";", lineterminator="\r\n").writerow(ligne)
        return tampon.getvalue()
    yield "\ufeff" + ecrire(COLONNES)
    filtre = "" if tout else "WHERE p.id = a.passage_id"
    for x in base.cx.execute(
            "SELECT d.*, p.annonce_id, p.annonce_version, p.regles_version, p.mode, p.recu_utc,"
            " p.decide_utc, a.suivi, a.type, v.contenu FROM decisions d JOIN passages p ON p.id = d.passage_id"
            " JOIN annonces a ON a.id = p.annonce_id JOIN annonces_versions v ON v.annonce_id = a.id"
            f" AND v.version = p.annonce_version {filtre} ORDER BY p.annonce_id, p.id, d.id"):
        a, det, motifs = json.loads(x["contenu"]), json.loads(x["detail"]), json.loads(x["motifs"])
        cote = det["cote"] or {}
        yield ecrire([
            x["annonce_id"], proteger(a["source"]), proteger(a["id_source"]), x["type"],
            proteger(a["titre"]), proteger(a["url"]), x["annonce_version"], proteger(x["profil_id"]),
            x["profil_version"], x["regles_version"], x["mode"], x["verdict"],
            " ".join(m["code"] for m in motifs), proteger(" ".join(m["texte"] for m in motifs)),
            x["devise"], _nombre(x["cout"]), _nombre(det["net"]), _nombre(x["marge"]),
            _nombre(det["rendement_pct"]), x["confiance"], cote.get("n"), _nombre(cote.get("mediane")),
            _nombre(cote.get("p25")), _nombre(cote.get("p75")), cote.get("base"),
            proteger(" ".join(r["id"] for r in cote.get("retenus", []))),
            proteger(" ".join(f"{i}:{c}" for i, c in cote.get("exclus", []))),
            proteger(" ; ".join(sorted({r["provenance"] for r in cote.get("retenus", [])}))),
            proteger(" ; ".join(f"{t['de']}>{t['vers']} {t['taux']} {t['date']} {t['source']}"
                                for t in det["taux"])),
            x["suivi"], x["recu_utc"], x["decide_utc"]])
