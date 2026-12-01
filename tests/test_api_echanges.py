"""API v0.6.0 : textes d'événement, échanges prévus, relances et « pourquoi ce client »."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import api  # noqa: E402

ECHANGES = pd.DataFrame([
    {"evenement_id": "EVT-001", "type_texte": "correction", "entree": "Regarde seulement les gels douche.",
     "evenement_cible": "EVT-002", "reponses": ""},
    {"evenement_id": "EVT-001", "type_texte": "question_precision", "entree": "Une phrase saisie.",
     "evenement_cible": "", "reponses": "Seulement ça>EVT-009|Tout>EVT-001"},
])


def ligne(evt, type_texte, texte, entree="", cible="", statut="valide"):
    return {"evenement_id": evt, "type_texte": type_texte, "entree": entree, "evenement_cible": cible,
            "texte": json.dumps(texte, ensure_ascii=False), "origine": "llm", "modele": "qwen2.5:7b",
            "date_generation": "2026-12-01", "version_consigne": "e1", "statut_validation": statut, "relu_par": "JM"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    ECHANGES.to_csv(tmp_path / "echanges.csv", index=False)
    pd.DataFrame([
        ligne("EVT-001", "reformulation", {"compris": "Compris : on cherche les allergènes.", "ingredients": ["linalool"]}),
        ligne("EVT-001", "correction", {"compris": "Compris : seulement les gels douche.", "ce_qui_change": "De 10 à 4 produits."},
              entree="regarde seulement les gels douche", cible="EVT-002"),
        ligne("EVT-001", "question_precision", {"question": "Toutes les roses ?",
                                                "reponses": [{"libelle": "Seulement ça", "evenement_cible": "EVT-009"}]},
              entree="une phrase saisie", statut="a_relire"),
    ]).to_csv(tmp_path / "textes.csv", index=False)
    monkeypatch.setattr(api, "ECHANGES", tmp_path / "echanges.csv")
    monkeypatch.setattr(api, "TEXTES_EVENEMENT", tmp_path / "textes.csv")
    return TestClient(api.app)


def test_la_reformulation_relue_est_servie_avec_les_phrases_prevues(client):
    r = client.get("/evenements/EVT-001/textes").json()
    assert r["origine_textes"] == "llm_valide"
    assert r["reformulation"]["compris"].startswith("Compris :")
    assert [p["type_texte"] for p in r["phrases_prevues"]] == ["correction", "question_precision"]
    assert client.get("/evenements/EVT-999/textes").status_code == 404


def test_une_phrase_prevue_est_reconnue_meme_tapee_autrement(client):
    r = client.get("/echanges", params={"evenement_id": "evt-001", "type_texte": "correction",
                                        "entree": "  Regarde SEULEMENT les gels   douche "})
    assert r.status_code == 200
    assert r.json()["evenement_cible"] == "EVT-002" and "4 produits" in r.json()["ce_qui_change"]


def test_une_phrase_non_prevue_ou_pas_relue_renvoie_la_liste_des_phrases(client):
    r = client.get("/echanges", params={"evenement_id": "EVT-001", "type_texte": "correction", "entree": "autre chose"})
    assert r.status_code == 404 and len(r.json()["phrases_prevues"]) == 2
    pas_relue = client.get("/echanges", params={"evenement_id": "EVT-001", "type_texte": "question_precision",
                                                "entree": "Une phrase saisie."})
    assert pas_relue.status_code == 404   # « a_relire » : jamais montré


def test_un_evenement_atteint_seulement_par_un_echange_n_est_pas_a_l_accueil(client):
    assert api.seulement_par_echange() == {"EVT-002", "EVT-009"}


def test_les_nouveaux_champs_sont_la_meme_vides(client):
    appel = client.get("/evenements/EVT-001/appels").json()["clients"][0]
    assert isinstance(appel["relances"], list) and isinstance(appel["pourquoi_client"], str)
    c = client.get(f"/comptes/{appel['compte_id']}").json()
    assert "potentiel" in c and "objet_dernier_contact" in c
    assert {e["a_l_accueil"] for e in client.get("/evenements").json()["evenements"]} <= {True, False}
