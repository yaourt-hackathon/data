import json
import sys
from pathlib import Path

import pandas as pd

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
    chiffres = ev.chiffres_actuels("reformulation", "EVT-001", "", ev.lire(ev.MART / "mrt_liste_appels.csv"))
    ligne = ev.ligne("EVT-001", "reformulation", {"compris": "Compris : relu.", "chiffres": chiffres}, "qwen2.5:7b")
    ligne["statut_validation"] = "valide"
    import pandas as pd
    pd.DataFrame([ligne], columns=ev.COLONNES).to_csv(sortie, index=False)
    appels = []
    monkeypatch.setattr(ev, "interroger", lambda c, m: appels.append(1) or {})
    ev.generer("qwen2.5:7b")
    d = pd.read_csv(sortie, dtype=str).fillna("")
    garde = d[(d["evenement_id"] == "EVT-001") & (d["type_texte"] == "reformulation")]
    assert json.loads(garde.iloc[0]["texte"])["compris"] == "Compris : relu."


def test_un_ingredient_s_arrete_au_separateur_de_l_etiquette():
    regles = pd.DataFrame({"evenement_id": ["EVT-004"], "role": ["direct"],
                           "motif_recherche": ["rosa damascena[^,;]{0,40}(oil|extract|water)"]})
    produits = pd.DataFrame({"ingredients": ["Rosa Damascena Flower Water* - Aqua/Water, Glycerin"]})
    assert ev.ingredients_cherches("EVT-004", regles, produits) == ["Rosa Damascena Flower Water"]


def test_un_titre_ne_prend_que_des_mots_de_la_source():
    source = "La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."
    assert ev.controler_titre("Rose de Damas : récolte divisée par deux", source) == ""
    assert "Impact" in ev.controler_titre("Impact sur l'industrie parfumerie", source)


def test_la_question_de_precision_reprend_les_choix():
    choix = ["Seulement la rose de Damas", "Toutes les roses"]
    assert ev.controler_question("Faut-il chercher seulement la rose de Damas, ou toutes les roses ?", choix) == ""
    assert ev.controler_question("Le brevet d'une formule ? ?", choix)
    assert ev.controler_question("Voulez-vous continuer ?", choix)


def test_un_refus_donne_une_seconde_chance_au_modele(monkeypatch):
    consignes = []
    reponses = iter([{"question": "a ? ?"}, {"question": "b ?"}])
    monkeypatch.setattr(ev, "interroger", lambda c, m: consignes.append(c) or next(reponses))
    r, motif = ev.demander("consigne", "qwen2.5:7b", lambda r: "" if r["question"] == "b ?" else "refus")
    assert r == {"question": "b ?"} and motif == ""
    assert "refusée (refus)" in consignes[1]


def test_un_texte_d_evenement_perime_est_signale_et_refait():
    appels = pd.DataFrame({"evenement_id": ["EVT-003", "EVT-005"], "groupe_appel": ["clients", "clients"],
                           "nb_probable": ["89", "84"]})
    texte = {"type_texte": "correction", "evenement_id": "EVT-003", "evenement_cible": "EVT-005",
             "texte": json.dumps({"chiffres": {"nb_avant": 89, "nb_produits": 84, "nb_clients": 1}})}
    assert not ev.perime(texte, appels)
    appels.loc[1, "nb_probable"] = "44"
    assert ev.perime(texte, appels)
