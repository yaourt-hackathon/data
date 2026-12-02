import json
"""Les contrôles qui empêchent un texte inventé d'arriver jusqu'au commercial.

Le LLM n'est pas appelé ici : on teste la préparation des faits et le filtre des réponses.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import textes_ia  # noqa: E402

APPEL = {"nom_compte": "Florame", "statut": "client", "nb_produits_analyses": 6, "nb_probable": 5, "nb_possible": 0}
PRODUITS = pd.DataFrame({"nom": ["Savon Lavande", "Gel Orange"], "elements_directs": ["lavande|citron", "orange"]})
EVENEMENT = {"titre": "Nouveaux allergènes de parfum à étiqueter", "source_nom": "Règlement (UE) 2023/1545",
             "question_type": "Compléter l'étiquette ou revoir le parfum ?", "date_echeance": "2028-07-31"}


@pytest.fixture
def bloc():
    return textes_ia.faits(APPEL, PRODUITS, EVENEMENT)


def test_les_faits_ne_contiennent_que_du_calcule(bloc):
    assert "5" in bloc and "6" in bloc
    assert "Savon Lavande (lavande, citron)" in bloc   # chaque produit avec SES ingrédients
    assert "Gel Orange (orange)" in bloc
    assert "fictive" in bloc                          # la relation est signalée comme inventée


def test_un_texte_fidele_est_garde(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    assert textes_ia.controler("5 produits sur 6 listent un ingrédient visé (83 %).", autorises) == ""


def test_un_chiffre_invente_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    assert "12" in textes_ia.controler("12 produits sont concernés.", autorises)


def test_le_vocabulaire_interdit_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    for texte in ["Vos produits sont non conformes.", "C'est illégal depuis 2023.", "Ce produit est interdit."]:
        assert textes_ia.controler(texte, autorises) == "vocabulaire interdit"


def test_un_texte_vide_ou_trop_long_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    assert textes_ia.controler("", autorises) == "texte vide ou trop long"
    assert textes_ia.controler("a" * 451, autorises) == "texte vide ou trop long"


def test_une_liste_d_arguments_devient_du_texte():
    textes = textes_ia.reponse_en_textes({"fait": " un  fait ", "question": "et vous ?",
                                          "arguments": ["premier", "second"]})
    assert textes == {"fait": "un fait", "question": "et vous ?", "relances": "", "pourquoi_client": "", "arguments": "premier. second."}


def test_une_reponse_illisible_ne_fait_pas_tomber_le_script():
    assert textes_ia.reponse_en_textes({}) == {"fait": "", "question": "", "relances": "", "pourquoi_client": "", "arguments": ""}


def test_une_obligation_inventee_est_refusee(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    assert textes_ia.controler("L'industrie doit réviser ses étiquettes.", autorises) == "invente une obligation"


def test_un_delai_invente_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    # « 5 » vient du nombre de produits : le chiffre est autorisé, la phrase est fausse.
    assert textes_ia.controler("Une nouvelle règle s'applique dans les 5 ans.", autorises) == "invente un délai"


def test_un_ingredient_absent_des_etiquettes_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    hors = textes_ia.vocabulaire_hors_faits(bloc, ["citron", "lavande", "orange", "geraniol"])
    assert hors == ["geraniol"]
    motif = textes_ia.controler("5 produits sur 6 contiennent du géraniol.", autorises, "fait", ["5", "6"], hors)
    assert motif == "ingrédient absent des étiquettes de ce compte : geraniol"


def test_un_fait_sans_les_nombres_de_la_detection_est_refuse(bloc):
    autorises = textes_ia.nombres_autorises(bloc)
    assert "5, 6" in textes_ia.controler("Vos produits sont concernés.", autorises, "fait", ["5", "6"])
    # la question, elle, n'a pas à citer de nombre
    assert textes_ia.controler("Compléter l'étiquette ou revoir le parfum ?", autorises, "question", ["5", "6"]) == ""


def test_les_relances_restent_une_liste_de_deux_questions(bloc):
    textes = textes_ia.reponse_en_textes({"relances": ["Faut-il revoir l'étiquette du savon ?", "La lavande vient-elle de Provence ?"]})
    assert json.loads(textes["relances"]) == ["Faut-il revoir l'étiquette du savon ?", "La lavande vient-elle de Provence ?"]
    assert textes_ia.controler(textes["relances"], textes_ia.nombres_autorises(bloc), "relances", [], []) == ""
    assert textes_ia.controler(json.dumps(["Une seule ?"]), set(), "relances", [], [])


def test_le_bloc_de_faits_donne_la_relation_et_la_source():
    compte = {"statut": "client", "classe_ca": "B", "dernier_contact": "2026-10-21", "objet_dernier_contact": "brief visage"}
    produits = pd.DataFrame({"nom": ["Savon doux", "Huile Lavande"], "elements_directs": ["citron", "citron|lavande"]})
    bloc = textes_ia.faits(APPEL, produits, EVENEMENT, compte)
    assert "dernier échange le 21/10/2026 (brief visage)" in bloc
    assert "Produits à citer : Huile Lavande (lavande, citron) ; Savon doux (citron)" in bloc


def test_la_relecture_enregistre_chaque_reponse(tmp_path, monkeypatch):
    sortie = tmp_path / "textes.csv"
    monkeypatch.setattr(textes_ia, "SORTIE", sortie)
    appels = pd.DataFrame({"evenement_id": ["EVT-001", "EVT-001"], "compte_id": ["CPT-001", "CPT-002"],
                           "nom_compte": ["Florame", "Cattier"], "statut": ["client", "prospect"],
                           "groupe_appel": ["clients", "prospects"], "rang": ["1", "1"], "nb_probable": ["5", "2"],
                           "nb_produits_analyses": ["6", "3"], "nb_possible": ["0", "0"]})
    lire = textes_ia.lire
    monkeypatch.setattr(textes_ia, "lire", lambda chemin: appels if "liste_appels" in str(chemin) else lire(chemin))
    lignes = [{"evenement_id": "EVT-001", "compte_id": c, "type_texte": t, "texte": x, "origine": "llm", "modele": "qwen2.5:7b",
               "date_generation": "2026-12-01", "statut_validation": "a_relire", "relu_par": "", "version_consigne": "v3"}
              for c, t, x in [("CPT-001", "fait", "Un fait."), ("CPT-001", "relances", '["A ?", "B ?"]'),
                              ("CPT-002", "fait", "Un autre fait.")]]
    pd.DataFrame(lignes, columns=textes_ia.COLONNES).to_csv(sortie, index=False)
    reponses = iter(["JM", "o", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(reponses))
    textes_ia.relire(rang_max=2)    # le prospect n'est pas proposé
    relu = pd.read_csv(sortie, dtype=str).fillna("")
    assert relu["statut_validation"].tolist() == ["valide", "rejete", "a_relire"]
    assert relu["relu_par"].tolist()[:2] == ["JM", "JM"]


def test_une_relance_passe_partout_ou_hors_sujet_est_refusee():
    bloc = textes_ia.faits(APPEL, PRODUITS, EVENEMENT, {"statut": "client", "classe_ca": "B",
                                                        "dernier_contact": "2026-10-21", "objet_dernier_contact": "brief visage"})
    ancres = textes_ia.ancres(bloc)
    bonne = json.dumps(["Faut-il une version du Savon Lavande sans citron ?", "Le brief visage intègre-t-il ce point ?"], ensure_ascii=False)
    assert textes_ia.controler(bonne, textes_ia.nombres_autorises(bloc), "relances", [], [], ancres) == ""
    vague = json.dumps(["Qui décide chez vous de l'étiquetage ?", "Comment voyez-vous l'avenir ?"], ensure_ascii=False)
    assert textes_ia.controler(vague, set(), "relances", [], [], ancres) == "relance passe-partout"
    hors_sujet = json.dumps(["Comment voyez-vous l'avenir ?", "Avez-vous des projets ?"], ensure_ascii=False)
    assert "sans lien" in textes_ia.controler(hors_sujet, set(), "relances", [], [], ancres)


def test_une_relance_peut_demander_doit_on_mais_pas_imposer():
    question = json.dumps(["Doit-on prévoir une alternative à la lavande ?", "La lavande est-elle garantie ?"], ensure_ascii=False)
    assert textes_ia.controler(question, set(), "relances") == ""
    ordre = json.dumps(["Vous devez changer la lavande ?", "La lavande est-elle garantie ?"], ensure_ascii=False)
    assert textes_ia.controler(ordre, set(), "relances") == "invente une obligation"


def test_un_mot_court_comme_rose_rattache_la_relance_a_l_evenement():
    bloc = "- Événement : Rose : la récolte bulgare divisée par deux\n- Produits à citer : Savon (rose)"
    relances = json.dumps(["La rose de vos savons est-elle sécurisée ?", "Avez-vous du stock de rose ?"], ensure_ascii=False)
    assert textes_ia.controler(relances, set(), "relances", [], [], textes_ia.ancres(bloc)) == ""
