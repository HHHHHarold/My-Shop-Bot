CREATE TABLE meta (cle TEXT PRIMARY KEY, valeur INTEGER NOT NULL) WITHOUT ROWID;
INSERT INTO meta VALUES ('revision_profils', 0);

CREATE TABLE regles_versions (
  version TEXT PRIMARY KEY, contenu TEXT NOT NULL, cree_utc TEXT NOT NULL);

CREATE TABLE profils (
  id TEXT PRIMARY KEY, actif INTEGER NOT NULL DEFAULT 0 CHECK (actif IN (0, 1)),
  exemple INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL);
CREATE TABLE profils_versions (
  profil_id TEXT NOT NULL REFERENCES profils(id), version INTEGER NOT NULL,
  contenu TEXT NOT NULL, cree_utc TEXT NOT NULL, PRIMARY KEY (profil_id, version));

CREATE TABLE annonces (
  id INTEGER PRIMARY KEY, type TEXT NOT NULL CHECK (type IN ('manuel', 'import', 'synthetique')),
  version INTEGER NOT NULL, hash TEXT NOT NULL, titre TEXT NOT NULL, source TEXT NOT NULL,
  categorie_n TEXT NOT NULL, marque_n TEXT NOT NULL, modele_n TEXT NOT NULL,
  empreinte TEXT NOT NULL, contenu TEXT NOT NULL,
  verdict TEXT CHECK (verdict IN ('ALERTE', 'A_VERIFIER', 'REJET')), passage_id INTEGER,
  marge_ref_e4 INTEGER, confiance_rang INTEGER, publication_utc TEXT,
  suivi TEXT NOT NULL DEFAULT '' CHECK (suivi IN ('', 'vu', 'ignore', 'achete')), suivi_utc TEXT,
  premiere_reception_utc TEXT NOT NULL, derniere_reception_utc TEXT NOT NULL);
CREATE INDEX annonces_recherche ON annonces (categorie_n, marque_n, modele_n);
CREATE INDEX annonces_empreinte ON annonces (empreinte);
CREATE INDEX annonces_tri ON annonces (verdict, marge_ref_e4 DESC, confiance_rang DESC,
                                       publication_utc DESC, id);

-- Une annonce est reconnue par source + identifiant, ou par son lien sans suivi.
CREATE TABLE identites (
  cle TEXT PRIMARY KEY, annonce_id INTEGER NOT NULL REFERENCES annonces(id)) WITHOUT ROWID;
CREATE INDEX identites_annonce ON identites (annonce_id);

CREATE TABLE annonces_versions (
  annonce_id INTEGER NOT NULL REFERENCES annonces(id), version INTEGER NOT NULL,
  contenu TEXT NOT NULL, recu_utc TEXT NOT NULL, PRIMARY KEY (annonce_id, version));

CREATE TABLE comparables (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, actif INTEGER NOT NULL DEFAULT 1, version INTEGER NOT NULL,
  cle_vente TEXT NOT NULL, date TEXT NOT NULL,
  statut TEXT NOT NULL CHECK (statut IN ('VENDU', 'AFFICHE', 'INVENDU')), marche TEXT NOT NULL,
  categorie_n TEXT NOT NULL, marque_n TEXT NOT NULL, modele_n TEXT NOT NULL,
  contenu TEXT NOT NULL, maj_utc TEXT NOT NULL);
CREATE INDEX comparables_cotation ON comparables (categorie_n, marque_n, modele_n, actif, date);

CREATE TABLE taux (
  de TEXT NOT NULL, vers TEXT NOT NULL, date TEXT NOT NULL, taux TEXT NOT NULL,
  source TEXT NOT NULL, PRIMARY KEY (de, vers, date));

-- Un passage = une annonce qui traverse le pipeline ; une décision par profil concerné.
CREATE TABLE passages (
  id INTEGER PRIMARY KEY, annonce_id INTEGER NOT NULL REFERENCES annonces(id),
  annonce_version INTEGER NOT NULL, regles_version TEXT NOT NULL REFERENCES regles_versions(version),
  verdict TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('normal', 'historique', 'replay')),
  envoi TEXT NOT NULL, recu_utc TEXT NOT NULL, decide_utc TEXT NOT NULL);
CREATE INDEX passages_annonce ON passages (annonce_id, id);
CREATE TABLE decisions (
  id INTEGER PRIMARY KEY, passage_id INTEGER NOT NULL REFERENCES passages(id),
  profil_id TEXT, profil_version INTEGER, verdict TEXT NOT NULL,
  motifs TEXT NOT NULL, detail TEXT NOT NULL, confiance TEXT, cout TEXT, marge TEXT, devise TEXT);
CREATE INDEX decisions_passage ON decisions (passage_id);

CREATE TABLE alertes (
  id INTEGER PRIMARY KEY, cle TEXT NOT NULL UNIQUE, annonce_id INTEGER NOT NULL REFERENCES annonces(id),
  passage_id INTEGER NOT NULL REFERENCES passages(id),
  nature TEXT NOT NULL CHECK (nature IN ('initiale', 'rearmement')),
  motif TEXT NOT NULL, contenu TEXT NOT NULL, cree_utc TEXT NOT NULL,
  UNIQUE (annonce_id, nature));
CREATE TABLE envois (
  id INTEGER PRIMARY KEY, alerte_id INTEGER NOT NULL REFERENCES alertes(id), canal TEXT NOT NULL,
  etat TEXT NOT NULL DEFAULT 'pending' CHECK (etat IN ('pending', 'sent', 'retry', 'failed')),
  ambigu INTEGER NOT NULL DEFAULT 0, tentatives INTEGER NOT NULL DEFAULT 0,
  prochain_essai_utc TEXT NOT NULL, en_cours_utc TEXT, derniere_tentative_utc TEXT,
  erreur TEXT NOT NULL DEFAULT '', cree_utc TEXT NOT NULL, envoye_utc TEXT,
  UNIQUE (alerte_id, canal));
CREATE INDEX envois_file ON envois (etat, prochain_essai_utc);
CREATE INDEX envois_debit ON envois (canal, derniere_tentative_utc);

-- Boîte de réception locale du simulateur : la clé unique rend un second envoi sans effet.
CREATE TABLE messages_simules (cle TEXT PRIMARY KEY, texte TEXT NOT NULL, lien TEXT NOT NULL,
                               recu_utc TEXT NOT NULL);

CREATE TABLE imports (
  id INTEGER PRIMARY KEY, genre TEXT NOT NULL, fichier TEXT NOT NULL, historique INTEGER NOT NULL,
  total INTEGER NOT NULL, acceptees INTEGER NOT NULL, doublons INTEGER NOT NULL,
  invalides INTEGER NOT NULL, avertissement TEXT NOT NULL, cree_utc TEXT NOT NULL);
CREATE TABLE imports_erreurs (
  import_id INTEGER NOT NULL REFERENCES imports(id), ligne INTEGER NOT NULL, motif TEXT NOT NULL);
CREATE INDEX imports_erreurs_import ON imports_erreurs (import_id);

CREATE TABLE mesures (
  id INTEGER PRIMARY KEY, genre TEXT NOT NULL, duree_us INTEGER NOT NULL, cree_utc TEXT NOT NULL);
CREATE INDEX mesures_genre ON mesures (genre, id);
