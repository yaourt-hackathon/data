"""La discussion en direct : les faits viennent du médaillon, et une réponse inventée n'est pas montrée.

Le LLM n'est pas appelé ici : on remplace appeler() par des réponses écrites à la main.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import discuter  # noqa: E402


@pytest.fixture(scope="module")
def d():
    return discuter.donnees()


@pytest.fixture(autouse=True)
def journal_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(discuter, "JOURNAL", tmp_path / "discussions.csv")


def repondre_avec(monkeypatch, d, reponses, **kw):
    """Fait répondre le « modèle » avec ces réponses, dans l'ordre."""
    reponses = iter(reponses)
    monkeypatch.setattr(discuter, "appeler", lambda consigne, modele, graine: next(reponses))
    return discuter.repondre(d, kw.pop("evenement_id", "EVT-003"), kw.pop("question", "Pourquoi Florame ?"), **kw)


def test_faits_compte_viennent_du_medaillon(d):
    bloc = discuter.faits_compte(d, "EVT-003", "CPT-001")
    assert "Florame" in bloc and "Sénat" in bloc
    assert "En exposition probable : 80" in bloc
    assert "rang 1 sur" in bloc


def test_faits_evenement_listent_les_clients_dans_l_ordre(d):
    bloc = discuter.faits_evenement(d, "EVT-003")
    assert "1. Florame" in bloc and bloc.index("1. Florame") < bloc.index("2. ")


def test_compte_hors_liste_refuse(d):
    with pytest.raises(KeyError):
        discuter.faits_compte(d, "EVT-003", "CPT-999")


def test_reponse_correcte_gardee(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": "Florame est en tête : 80 produits sur 231 en exposition probable.",
                                        "faits_utilises": ["Classement", "Inventé"]}], compte_id="CPT-001")
    assert r["statut"] == "non_relue"
    assert r["faits_utilises"] == ["Classement"]   # une étiquette qui n'existe pas dans les faits est retirée


def test_chiffre_invente_refuse_puis_second_essai(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": "Florame a 95 produits concernés."},
                                       {"reponse": "Florame a 80 produits en exposition probable."}], compte_id="CPT-001")
    assert r["statut"] == "non_relue" and "80" in r["reponse"]


def test_deux_reponses_refusees_rien_d_invente(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": "Ces produits sont non conformes."},
                                       {"reponse": "Le prix va monter de 40 %."}], compte_id="CPT-001")
    assert r["statut"] == "refusee" and r["motif"]
    assert r["reponse"] == discuter.NE_SAIT_PAS   # le commercial voit la même phrase que pour une info absente


def test_ne_sait_pas_passe(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": discuter.NE_SAIT_PAS}], compte_id="CPT-001",
                      question="Quel est le prix de la lavande ?")
    assert r["statut"] == "non_relue" and r["faits_utilises"] == []


def test_obligation_autorisee_seulement_si_dans_les_faits(d):
    bloc_001 = discuter.faits_evenement(d, "EVT-001")   # la source parle d'« obligation d'étiquetage »
    bloc_003 = discuter.faits_evenement(d, "EVT-003")
    texte = "C'est une obligation d'étiquetage, pas une interdiction."
    assert discuter.controler(texte, bloc_001, []) == ""
    assert discuter.controler(texte, bloc_003, []) == "invente une obligation"


def test_ingredient_hors_faits_refuse(d):
    bloc = discuter.faits_compte(d, "EVT-003", "CPT-001")
    assert "ingrédient" in discuter.controler("Pensez aussi au géraniol dans les produits de Florame.", bloc, ["geraniol"])


def test_modele_absent(monkeypatch, d):
    def absent(*a):
        raise discuter.ModeleIndisponible("pas d'Ollama")
    monkeypatch.setattr(discuter, "appeler", absent)
    with pytest.raises(discuter.ModeleIndisponible):
        discuter.repondre(d, "EVT-003", "Bonjour", "CPT-001")


def test_reponse_seche_refusee(d):
    bloc = discuter.faits_evenement(d, "EVT-003")
    assert "trop courte" in discuter.controler("Florame en premier.", bloc, [])
