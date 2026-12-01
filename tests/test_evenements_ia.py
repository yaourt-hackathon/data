import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import evenements_ia as ev


def test_la_phrase_tapee_est_comparee_sans_majuscules_ni_point():
    assert ev.normaliser_entree("  Regarde seulement la lavande FINE,  pas le lavandin. ") == \
        "regarde seulement la lavande fine, pas le lavandin"


def test_un_chiffre_invente_est_refuse():
    motif = ev.controler_champs({"accroche": "152 produits de vos clients sont concernés."}, {"89", "5"}, ["accroche"])
    assert "chiffre absent" in motif


def test_un_nombre_d_ingredients_est_refuse():
    motif = ev.controler_champs({"a_verifier": "On a repéré 12 ingrédients."}, {"12"}, ["a_verifier"])
    assert "nombre d'ingrédients" in motif


def test_non_conforme_est_refuse():
    motif = ev.controler_champs({"compris": "Compris : produits non conformes."}, set(), ["compris"])
    assert "vocabulaire interdit" in motif


def test_un_texte_valide_n_est_jamais_reecrit(tmp_path, monkeypatch):
    sortie = tmp_path / "textes.csv"
    monkeypatch.setattr(ev, "SORTIE", sortie)
    ligne = ev.ligne("EVT-001", "reformulation", {"compris": "Compris : relu."}, "qwen2.5:7b")
    ligne["statut_validation"] = "valide"
    import pandas as pd
    pd.DataFrame([ligne], columns=ev.COLONNES).to_csv(sortie, index=False)
    appels = []
    monkeypatch.setattr(ev, "interroger", lambda c, m: appels.append(1) or {})
    ev.generer("qwen2.5:7b")
    d = pd.read_csv(sortie, dtype=str).fillna("")
    garde = d[(d["evenement_id"] == "EVT-001") & (d["type_texte"] == "reformulation")]
    assert json.loads(garde.iloc[0]["texte"])["compris"] == "Compris : relu."
