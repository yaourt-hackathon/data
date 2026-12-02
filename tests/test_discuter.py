"""La discussion en direct : les faits viennent du médaillon, et une réponse inventée n'est pas montrée.

Le LLM n'est pas appelé ici : on remplace appeler() par des réponses écrites à la main.
"""
import itertools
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
    """Fait répondre le « modèle » avec ces réponses, dans l'ordre, puis répète la dernière (3 essais au plus)."""
    suite = itertools.chain(reponses, itertools.repeat(reponses[-1]))
    monkeypatch.setattr(discuter, "appeler", lambda consigne, modele, graine: next(suite))
    return discuter.repondre(d, kw.pop("evenement_id", "EVT-003"), kw.pop("question", "Qu'en penses-tu ?"), **kw)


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
        discuter.repondre(d, "EVT-003", "Qu'en penses-tu ?", "CPT-001")


def test_reponse_seche_refusee(d):
    bloc = discuter.faits_evenement(d, "EVT-003")
    assert "trop courte" in discuter.controler("Florame en premier.", bloc, [])


@pytest.mark.parametrize("texte, attendus", [
    ("La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025.", ["EVT-006", "EVT-004"]),
    ("Les prix de la lavande fine montent", ["EVT-005", "EVT-003"]),
    ("la lavande", ["EVT-003"]),
    ("nouveaux allergènes de parfum", ["EVT-001"]),
    ("geraniol", ["EVT-001"]),
    ("la rose devient un allergène à étiqueter", ["EVT-004", "EVT-001"]),
    ("Le prix de la vanille explose", []),
])
def test_trouver_evenements(d, texte, attendus):
    assert discuter.trouver_evenements(d, texte) == attendus


def test_sujet_inconnu_sans_modele(monkeypatch, d):
    def interdit(*a):
        raise AssertionError("le modèle ne doit pas être appelé pour un sujet inconnu")
    monkeypatch.setattr(discuter, "appeler", interdit)
    r = discuter.saisir_sujet(d, "Le prix de la vanille explose")
    assert r["statut"] == "inconnu" and r["evenements"] == [] and "pas encore dans nos données" in r["reponse"]


def test_sujet_trouve_compris(monkeypatch, d):
    monkeypatch.setattr(discuter, "appeler", lambda c, m, g: {"compris": "Compris : vous voulez suivre la récolte de rose de Damas."})
    r = discuter.saisir_sujet(d, "La récolte de rose de Damas a été divisée par deux.")
    assert r["statut"] == "trouve" and r["motif"] == ""
    assert [e["evenement_id"] for e in r["evenements"]] == ["EVT-006", "EVT-004"]
    # les chiffres viennent du code, chacun à côté de son événement
    assert "« Rose de Damas : la récolte bulgare divisée par deux » : 33 produits" in r["reponse"]
    assert r["reponse"].endswith("Lequel voulez-vous ?")


def test_sujet_compris_avec_chiffre_refuse(monkeypatch, d):
    monkeypatch.setattr(discuter, "appeler", lambda c, m, g: {"compris": "Compris : la rose de Damas, avec 56 produits touchés."})
    r = discuter.saisir_sujet(d, "La récolte de rose de Damas a été divisée par deux.")
    assert r["motif"] and r["compris"].startswith("Compris : voici")


def test_sujet_phrase_refusee_remplacee_par_le_code(monkeypatch, d):
    monkeypatch.setattr(discuter, "appeler", lambda c, m, g: {"compris": "Compris : la récolte a baissé, ces produits sont non conformes."})
    r = discuter.saisir_sujet(d, "La récolte de rose de Damas a été divisée par deux.")
    assert r["statut"] == "trouve" and r["motif"]
    assert "non conformes" not in r["reponse"] and "Lequel voulez-vous ?" in r["reponse"]


def test_penurie_refusee_quand_la_source_dit_l_inverse(d):
    bloc = discuter.faits_compte(d, "EVT-003", "CPT-001")
    assert "spécule" in discuter.controler("Il y a un risque de pénurie de lavande pour vos produits.", bloc, [])


@pytest.mark.parametrize("bonjour", ["hello", "Bonjour !", "merci", "salut", "help", "tu fais quoi ?"])
def test_salutation_sans_modele(monkeypatch, d, bonjour):
    def interdit(*a):
        raise AssertionError("pas de modèle pour une salutation")
    monkeypatch.setattr(discuter, "appeler", interdit)
    r = discuter.repondre(d, "EVT-003", bonjour, "CPT-001")
    assert "Florame" in r["reponse"] and r["reponse"].startswith("Bonjour") and r["statut"] == "code"


def test_parle_au_kam_pas_au_client(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": "Pourriez-vous me confirmer vos préoccupations sur vos produits à la lavande ?"},
                                       {"reponse": "Florame a 80 produits sur 231 en exposition probable, surtout à la lavande."}],
                      compte_id="CPT-001", question="Et alors ?")
    assert r["statut"] == "non_relue" and "Florame a 80" in r["reponse"]


def test_pas_de_nombre_d_exemples_dans_les_faits(d):
    bloc = discuter.faits_compte(d, "EVT-003", "CPT-001")
    assert "cités sur" not in bloc and "exemples :" in bloc
    assert "chiffre absent" in discuter.controler("Citez les 12 produits en exposition probable de Florame.", bloc, [])


def test_format_interne_recopie_refuse(d):
    bloc = discuter.faits_compte(d, "EVT-003", "CPT-001")
    assert "format interne" in discuter.controler("Citez par exemple Composition Relax (lavande) et l'Eau Florale de Lavande Bio.", bloc, [])


def test_phrase_au_client_entre_guillemets_permise(monkeypatch, d):
    r = repondre_avec(monkeypatch, d, [{"reponse": "Proposez un point avec son équipe : « Voulez-vous qu'on regarde ensemble "
                                                   "l'origine de la lavande de vos produits ? »"}],
                      compte_id="CPT-001", question="Une idée de phrase pour lui ?")
    assert r["statut"] == "non_relue"


@pytest.mark.parametrize("question, attendu", [
    ("Pourquoi Florame est en tête ?", "Florame est n°1 sur 5 clients"),
    ("Quels produits je cite ?", "80 des 231 produits de Florame"),
    ("C'est quoi la source ?", "Source : Sénat"),
    ("Qu'est-ce que je propose en fin d'appel ?", "Proposez un point"),
    ("Que dire s'il hésite ?", "S'il hésite : « Doit-on prévoir"),
    ("Comment je commence ?", "posez la question : « Souhaitez-vous"),
    ("Quand est-ce qu'on s'est parlé ?", "le 21/10/2026 (brief gamme visage bio)"),
    ("Combien de produits sont en exposition possible ?", "0 produit de Florame en exposition possible"),
    ("Est-ce que ses produits sont non conformes ?", "On ne parle jamais de non-conformité"),
    ("C'est quoi l'échéance ?", "Pas d'échéance réglementaire"),
    ("Résume-moi la situation de Florame en une phrase.", "Florame est n°1 sur 5 pour « Lavande"),
])
def test_questions_courantes_sans_modele(monkeypatch, d, question, attendu):
    def interdit(*a):
        raise AssertionError("une question courante ne passe pas par le modèle")
    monkeypatch.setattr(discuter, "appeler", interdit)
    r = discuter.repondre(d, "EVT-003", question, "CPT-001")
    assert r["statut"] == "donnees" and attendu in r["reponse"]


def test_qui_appeler_en_premier_sans_modele(monkeypatch, d):
    monkeypatch.setattr(discuter, "appeler", lambda *a: (_ for _ in ()).throw(AssertionError("pas de modèle")))
    r = discuter.repondre(d, "EVT-003", "Qui j'appelle en premier ?")
    assert r["reponse"].startswith("Dans l'ordre : 1. Florame (80 sur 231), 2. Coslys (9 sur 245)")


@pytest.mark.parametrize("question", ["Le prix de la lavande va monter ?", "Pourquoi la lavande est en crise ?", "Qu'en penses-tu ?"])
def test_questions_libres_vont_au_modele(d, question):
    assert discuter.reponse_directe(d, "EVT-003", question, "CPT-001") is None


def test_ingredients_calcules_par_le_code(d):
    texte, _ = discuter.reponse_directe(d, "EVT-001", "Quels ingrédients posent problème chez Florame ?", "CPT-001")
    assert texte.startswith("Chez Florame, les ingrédients visés les plus fréquents") and "162 produits sur 231" in texte
    assert "linalool" not in texte   # un ancien allergène (indice) n'est pas « un problème »


def test_echeance_reglementaire(d):
    texte, _ = discuter.reponse_directe(d, "EVT-001", "C'est quoi l'échéance ?", "CPT-001")
    assert texte.startswith("Échéance : 31/07/2028")


def test_une_date_en_lettres_reste_une_date():
    bloc = "Notes du KAM : pas dispo, rappeler le 15/12. Dernier échange : le 27/08/2026."
    assert discuter.controler("Le client n'est pas disponible, il souhaite être rappelé le 15 décembre 2026.", bloc, []) == ""
    assert discuter.controler("Je vous appelle après notre échange du 27 août sur les volumes.", bloc, []) == ""
    assert "date absente" in discuter.controler("Le client souhaite être rappelé le 16 décembre prochain.", bloc, [])


@pytest.mark.parametrize("question", ["combien fait 1 plus 1", "C'est quoi la capitale de la France ?", "Combien ?"])
def test_une_question_vague_hors_sujet_ne_donne_pas_nos_chiffres(question):
    assert discuter.intention(question, "CPT-001", "Florame", "Lavande : la filière française en crise") is None
    assert discuter.intention(question, None, "", "Lavande : la filière française en crise") is None


@pytest.mark.parametrize("question, attendu", [
    ("Combien de produits sont en exposition possible ?", "produits"),
    ("Combien chez Florame ?", "combien"),
    ("C'est quoi cette crise de la lavande ?", "resume"),
    ("Qui j'appelle en premier ?", None),
])
def test_une_question_vague_sur_le_sujet_reste_courante(question, attendu):
    assert discuter.intention(question, "CPT-001", "Florame", "Lavande : la filière française en crise") == attendu


def test_qui_appeler_au_niveau_evenement():
    assert discuter.intention("Qui j'appelle en premier ?", None, "", "Lavande : la filière française en crise") == "appeler"


@pytest.mark.parametrize("question", ["Il faut qu'il change de fournisseur ?", "Qu'est-ce qu'il doit faire ?", "Il devrait arrêter la lavande ?"])
def test_un_conseil_au_client_renvoie_au_fait_et_a_la_question(question):
    assert discuter.intention(question, "CPT-001", "Florame", "Lavande : la filière française en crise") == "conseil"


def test_une_date_en_lettres_dans_les_notes_autorise_la_meme_date():
    bloc = "Notes du KAM : ok lavande FR pr gamme visage, inquiet dispo, rappeler le 15 décembre"
    assert discuter.controler("Le client est d'accord pour la lavande française. Rappel prévu le 15/12.", bloc, []) == ""
    assert discuter.controler("Le client est d'accord pour la lavande française. Rappel prévu le 15 décembre.", bloc, []) == ""
