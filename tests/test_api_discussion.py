"""API v0.7.0 : POST /discussion et GET /discussion/disponible, sans appeler le vrai modèle."""
import itertools
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import api  # noqa: E402
import discuter  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(discuter, "JOURNAL", tmp_path / "discussions.csv")
    return TestClient(api.app)


def modele(monkeypatch, *reponses):
    """Le « modèle » répond ces textes, dans l'ordre."""
    suite = itertools.chain(reponses, itertools.repeat(reponses[-1]))   # 3 essais au plus
    monkeypatch.setattr(discuter, "appeler", lambda consigne, m, graine: {"reponse": next(suite), "faits_utilises": ["Classement"]})


def test_reponse_non_relue(client, monkeypatch):
    modele(monkeypatch, "Florame est en tête : 80 de ses 231 produits analysés sont en exposition probable.")
    r = client.post("/discussion", json={"evenement_id": "evt-003", "compte_id": "cpt-001", "question": "Qu'en penses-tu ?"})
    assert r.status_code == 200
    j = r.json()
    assert j["statut"] == "non_relue" and j["faits_utilises"] == ["Classement"]
    assert j["source_nom"].startswith("Sénat") and "non relue" in j["avertissement"]


def test_reponse_refusee_affiche_ne_sait_pas(client, monkeypatch):
    modele(monkeypatch, "Ces produits sont non conformes.", "Le prix va monter de 40 %.")
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "compte_id": "CPT-001", "question": "Et le prix ?"})
    assert r.json()["statut"] == "refusee"
    assert r.json()["reponse"] == discuter.NE_SAIT_PAS


def test_question_sur_l_evenement(client, monkeypatch):
    modele(monkeypatch, "Appelez d'abord Florame : 80 produits sur 231 en exposition probable.")
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "question": "Qui j'appelle en premier ?"})
    assert r.status_code == 200 and r.json()["compte_id"] == ""


def test_evenement_ou_compte_inconnu(client):
    assert client.post("/discussion", json={"evenement_id": "EVT-999", "question": "Bonjour ?"}).status_code == 404
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "compte_id": "CPT-999", "question": "Bonjour ?"})
    assert r.status_code == 404 and "CPT-999" in r.json()["detail"]


def test_modele_absent_503(client, monkeypatch):
    def absent(*a):
        raise discuter.ModeleIndisponible("Ollama ne répond pas")
    monkeypatch.setattr(discuter, "appeler", absent)
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "question": "Qu'en penses-tu ?"})
    assert r.status_code == 503 and "indisponible" in r.json()["detail"]


def test_question_trop_longue_422(client):
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "question": "x" * 301})
    assert r.status_code == 422


def test_disponible(client, monkeypatch):
    monkeypatch.setattr(discuter, "disponible", lambda modele=discuter.MODELE_DEFAUT: (False, "Ollama ne répond pas"))
    assert client.get("/discussion/disponible").json() == {"disponible": False, "modele": discuter.MODELE_DEFAUT,
                                                           "detail": "Ollama ne répond pas"}


def test_chaque_echange_est_journalise(client, monkeypatch):
    modele(monkeypatch, "Florame est en tête : 80 de ses 231 produits analysés sont en exposition probable.",
           "Ces produits sont non conformes.", "Ces produits restent non conformes chez Florame.")
    client.post("/discussion", json={"evenement_id": "EVT-003", "compte_id": "CPT-001", "question": "Pourquoi ?"})
    client.post("/discussion", json={"evenement_id": "EVT-003", "compte_id": "CPT-001", "question": "Et alors, on fait quoi ?"})
    j = pd.read_csv(discuter.JOURNAL, dtype=str).fillna("")
    assert list(j["statut"]) == ["non_relue", "refusee"]
    assert j.loc[1, "motif"] == "vocabulaire interdit"


def test_routes_existantes_inchangees(client):
    """La règle de livraison : on ajoute, on ne retire rien."""
    chemins = client.get("/openapi.json").json()["paths"]
    for route in ["/discussion/sujet", "/health", "/evenements", "/evenements/{evenement_id}/appels", "/comptes/{compte_id}",
                  "/evenements/{evenement_id}/textes", "/echanges", "/marques", "/exposition"]:
        assert route in chemins
    assert set(client.get("/health").json()) == {"status", "factice", "mart_present", "gold_present", "appels_present"}


def test_saisir_un_sujet(client, monkeypatch):
    monkeypatch.setattr(discuter, "appeler", lambda c, m, g: {"compris": "Compris : vous voulez suivre la récolte de rose de Damas."})
    r = client.post("/discussion/sujet", json={"texte": "La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."})
    assert r.status_code == 200
    j = r.json()
    assert j["statut"] == "trouve" and [e["evenement_id"] for e in j["evenements"]] == ["EVT-006", "EVT-004"]
    assert all(e["nb_produits"] > 0 and e["source_nom"] for e in j["evenements"])


def test_saisir_un_sujet_inconnu(client):
    r = client.post("/discussion/sujet", json={"texte": "Le prix de la vanille explose"})
    assert r.status_code == 200 and r.json()["statut"] == "inconnu"
    j = pd.read_csv(discuter.JOURNAL, dtype=str).fillna("")
    assert j.loc[0, "statut"] == "sujet_inconnu"


def test_question_courante_repondue_par_le_code(client):
    r = client.post("/discussion", json={"evenement_id": "EVT-003", "compte_id": "CPT-001", "question": "Quels produits je cite ?"})
    assert r.status_code == 200 and r.json()["statut"] == "donnees" and "80 des 231" in r.json()["reponse"]
