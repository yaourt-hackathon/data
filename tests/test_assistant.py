"""L'assistant d'appel : préparer, ajuster, compte rendu. Le LLM est remplacé par des réponses écrites à la main."""
import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import api  # noqa: E402
import assistant  # noqa: E402
import discuter  # noqa: E402

BONNE = {"accroche": "Bonjour, je reviens vers vous après notre échange du 21/10/2026 sur le brief gamme visage bio.",
         "prochaine_etape": "Voulez-vous qu'on organise un point avec votre équipe technique sur vos prochains lancements ?",
         "texte": "80 de vos 231 produits analysés sont en exposition probable, dont votre Eau Florale de Lavande Bio.",
         "compte_rendu": "Le client utilise de la lavande française pour sa gamme visage et attend une proposition.",
         "prochaine_action": "Envoyer une proposition au client."}
MAUVAISE = {k: "Ces produits sont non conformes, il faudra tout retirer sous 6 mois." for k in BONNE}


@pytest.fixture(scope="module")
def d():
    return discuter.donnees()


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(discuter, "JOURNAL", tmp_path / "j.csv")


def modele(monkeypatch, *reponses):
    """Le « modèle » répond ces réponses dans l'ordre, puis répète la dernière (3 essais au plus)."""
    suite = itertools.chain(reponses, itertools.repeat(reponses[-1]))
    monkeypatch.setattr(assistant, "appeler", lambda c, m, g: next(suite))


def test_preparer_reprend_les_textes_relus(monkeypatch, d):
    modele(monkeypatch, BONNE)
    r = assistant.preparer(d, "EVT-003", "CPT-001")
    origines = {e["etape"]: e["origine"] for e in r["etapes"]}
    assert origines["Accroche"] == "ia_non_relue" and origines["Prochaine étape"] == "ia_non_relue"
    assert origines["Le fait"] == "relu" and origines["La question"] == "relu"
    assert sum(e["etape"].startswith("Si le client") for e in r["etapes"]) == 2


def test_preparer_refuse_remplace_par_le_code(monkeypatch, d):
    modele(monkeypatch, MAUVAISE, MAUVAISE)
    r = assistant.preparer(d, "EVT-003", "CPT-001")
    accroche = r["etapes"][0]
    assert accroche["origine"] == "code" and "21/10/2026" in accroche["texte"]
    assert not any("non conformes" in e["texte"] for e in r["etapes"]) and r["motifs"]


def test_ajuster_garde_les_chiffres_et_la_source(monkeypatch, d):
    modele(monkeypatch, BONNE)
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "plus_court")
    assert r["statut"] == "non_relue" and r["texte"].endswith("04/12/2025.") and "80" in r["texte"]


def test_ajuster_chiffre_perdu_rend_l_origine(monkeypatch, d):
    modele(monkeypatch, {"texte": "Votre Eau Florale de Lavande Bio contient de la lavande."},
           {"texte": "Votre Eau Florale de Lavande Bio contient de la lavande."})
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "plus_court")
    assert r["statut"] == "refusee" and r["texte"] == fait and "chiffre perdu" in r["motif"]


def test_ajuster_libre_sans_precision(d):
    with pytest.raises(ValueError):
        assistant.ajuster(d, "EVT-003", "CPT-001", "Une phrase à ajuster.", "libre", "")


def test_compte_rendu(monkeypatch, d):
    modele(monkeypatch, BONNE)
    r = assistant.compte_rendu(d, "EVT-003", "CPT-001", "ok lavande FR pr gamme visage, veut une propale")
    assert r["origine"] == {"compte_rendu": "ia_non_relue", "prochaine_action": "ia_non_relue"}
    assert r["ecrit_dans_crm"] is False


def test_compte_rendu_date_inventee_refusee(monkeypatch, d):
    invente = {"compte_rendu": "Le client attend une proposition avant le 15/01/2027.", "prochaine_action": "Rappeler le 15/01/2027."}
    modele(monkeypatch, invente, invente)
    r = assistant.compte_rendu(d, "EVT-003", "CPT-001", "veut une propale")
    assert "15" not in r["compte_rendu"] and r["prochaine_action"] == "" and r["motifs"]


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    return TestClient(api.app)


def test_routes_assistant(client, monkeypatch):
    modele(monkeypatch, BONNE, BONNE, BONNE)
    corps = {"evenement_id": "evt-003", "compte_id": "cpt-001"}
    assert client.post("/assistant/preparer", json=corps).status_code == 200
    fait = assistant.contexte(discuter.donnees(), "EVT-003", "CPT-001")[1]["fait"]
    r = client.post("/assistant/ajuster", json=corps | {"texte": fait, "consigne": "plus_direct"})
    assert r.status_code == 200 and r.json()["statut"] == "non_relue"
    r = client.post("/assistant/compte-rendu", json=corps | {"notes": "veut une propale"})
    assert r.status_code == 200 and r.json()["ecrit_dans_crm"] is False


def test_routes_assistant_erreurs(client, monkeypatch):
    assert client.post("/assistant/preparer", json={"evenement_id": "EVT-003", "compte_id": "CPT-999"}).status_code == 404
    r = client.post("/assistant/ajuster", json={"evenement_id": "EVT-003", "compte_id": "CPT-001",
                                                "texte": "Une phrase à ajuster.", "consigne": "libre"})
    assert r.status_code == 422

    def absent(*a):
        raise discuter.ModeleIndisponible("pas d'Ollama")
    monkeypatch.setattr(assistant, "appeler", absent)
    assert client.post("/assistant/preparer", json={"evenement_id": "EVT-003", "compte_id": "CPT-001"}).status_code == 503


def test_preparer_refuse_une_etape_qui_repete_la_question(monkeypatch, d):
    repete = BONNE | {"prochaine_etape": "Souhaitez-vous sécuriser l'origine de la lavande de vos produits pour vos prochains lancements ?"}
    modele(monkeypatch, repete, repete)
    r = assistant.preparer(d, "EVT-003", "CPT-001")
    assert r["etapes"][-1]["origine"] == "code" and "répète" in r["motifs"]["prochaine_etape"]


def test_ajuster_plus_direct_qui_rallonge_et_conseille(monkeypatch, d):
    long = {"texte": "Florame, 80 de vos 231 produits analysés sont en exposition probable. Votre Eau Florale de Lavande Bio et "
                     "d'autres produits comme Composition Relax (lavande) sont concernés. La filière traverse une crise. "
                     "Vous devriez sécuriser l'origine de la lavande."}
    modele(monkeypatch, long, long)
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "plus_direct")
    assert r["statut"] == "refusee" and r["texte"] == fait


def test_compte_rendu_sans_chiffres_de_la_detection(monkeypatch, d):
    ajoute = {"compte_rendu": "Le client a 80 de ses 231 produits en exposition probable et veut une proposition.",
              "prochaine_action": "Envoyer une proposition au client."}
    modele(monkeypatch, ajoute, ajoute)
    r = assistant.compte_rendu(d, "EVT-003", "CPT-001", "veut une propale")
    assert r["origine"]["compte_rendu"] == "code" and "80" not in r["compte_rendu"]


def test_elision_ratee_refusee(monkeypatch, d):
    rate = {"compte_rendu": "Le KAM a noté que l'client est inquiet pour la disponibilité.", "prochaine_action": "Envoyer une proposition."}
    modele(monkeypatch, rate, rate)
    r = assistant.compte_rendu(d, "EVT-003", "CPT-001", "client inquiet dispo")
    assert r["origine"]["compte_rendu"] == "code"


def test_pas_de_formule_de_lettre_ni_de_pave(monkeypatch, d):
    lettre = BONNE | {"accroche": "Madame, Monsieur, je me permets de vous appeler au sujet de la lavande."}
    pave = BONNE | {"accroche": "Bonjour, je reviens vers vous après notre échange du 21/10/2026 sur le brief gamme visage bio, "
                                "pour faire le point sur la lavande de vos produits et sur vos prochains lancements de la gamme."}
    for mauvaise in (lettre, pave):
        modele(monkeypatch, mauvaise, mauvaise)
        r = assistant.preparer(d, "EVT-003", "CPT-001")
        assert r["etapes"][0]["origine"] == "code" and "Madame" not in r["etapes"][0]["texte"]


def test_accroche_qui_parle_a_la_marque(monkeypatch, d):
    marque = BONNE | {"accroche": "Bonjour Florame, vous vous rappelez de notre échange sur la gamme visage bio ?"}
    modele(monkeypatch, marque, marque)
    assert assistant.preparer(d, "EVT-003", "CPT-001")["etapes"][0]["origine"] == "code"


def test_ajuster_libre_peut_citer_la_relation(monkeypatch, d):
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    libre = {"texte": "Depuis notre échange sur le brief gamme visage bio, on a regardé vos étiquettes : votre Eau Florale de "
                      "Lavande Bio contient de la lavande, et 80 de vos 231 produits analysés sont en exposition probable."}
    modele(monkeypatch, libre)
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "libre", "Mentionne le brief gamme visage bio")
    assert r["statut"] == "non_relue" and "brief gamme visage bio" in r["texte"]


@pytest.mark.parametrize("champ, texte", [
    ("accroche", "Bonjour Mme Dupont, on avait parlé du brief gamme visage bio."),
    ("accroche", "Bonjour, on a discuté de la lavande il y a quelques jours."),
    ("accroche", "Bonjour, je vous rappelle au sujet de vos produits."),
    ("prochaine_etape", "Pouvons-nous organiser une réunion pour parler des alternatives en cas de pénurie ?"),
])
def test_preparer_refuse_les_inventions(monkeypatch, d, champ, texte):
    mauvaise = BONNE | {champ: texte}
    modele(monkeypatch, mauvaise, mauvaise)
    r = assistant.preparer(d, "EVT-003", "CPT-001")
    etape = r["etapes"][0] if champ == "accroche" else r["etapes"][-1]
    assert etape["origine"] == "code" and champ in r["motifs"]


def test_ajuster_libre_qui_ignore_la_consigne(monkeypatch, d):
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    ignore = {"texte": "80 de vos 231 produits sont en exposition probable, dont votre Eau Florale de Lavande Bio."}
    modele(monkeypatch, ignore, ignore)
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "libre", "Mentionne le brief gamme visage bio")
    assert r["statut"] == "refusee" and "consigne" in r["motif"]


def test_ajuster_libre_intro_quand_la_reecriture_perd_un_chiffre(monkeypatch, d):
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    perd = {"texte": "Suite au brief gamme visage bio, votre Eau Florale de Lavande Bio contient de la lavande.",
            "intro": "Suite à notre échange sur le brief gamme visage bio :"}
    modele(monkeypatch, perd)
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "libre", "Mentionne le brief gamme visage bio")
    assert r["statut"] == "non_relue"
    assert r["texte"].startswith("Suite à notre échange sur le brief gamme visage bio, votre Eau Florale")
    assert "80 de vos 231" in r["texte"] and r["texte"].endswith("04/12/2025.")


def test_recemment_refuse_partout(monkeypatch, d):
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    recent = {"texte": "Votre Eau Florale de Lavande Bio contient de la lavande.",
              "intro": "Concernant la gamme visage bio que nous avons briefée récemment :"}
    modele(monkeypatch, recent)
    r = assistant.ajuster(d, "EVT-003", "CPT-001", fait, "libre", "Mentionne le brief gamme visage bio")
    assert r["statut"] == "refusee" and "récemment" not in r["texte"]


def test_compte_rendu_garde_les_mots_des_notes(monkeypatch, d):
    modele(monkeypatch, {"compte_rendu": "Le client n'est pas disponible et s'intéresse à la lavande fine. Il demande à être rappelé le 15/12.",
                         "prochaine_action": "Rappeler le client le 15/12."})
    r = assistant.compte_rendu(d, "EVT-003", "CPT-001", "pas dispo, rappeler le 15/12, intéressé par la lavande fine")
    assert r["origine"]["compte_rendu"] == "ia_non_relue" and "lavande fine" in r["compte_rendu"]


@pytest.mark.parametrize("texte, propose", [
    ("Pourriez-vous me faire part de vos préoccupations concernant l'origine de la lavande ?", False),
    ("Pourriez-vous nous donner votre avis sur la meilleure façon de gérer les allergènes ?", False),
    ("Voulez-vous qu'on regarde ensemble ces produits avec votre équipe technique ?", True),
    ("On cale un point la semaine prochaine pour voir les alternatives ?", True),
    ("Je vous envoie des échantillons de lavande fine pour vos essais ?", True),
])
def test_la_prochaine_etape_propose_une_action(texte, propose):
    assert bool(assistant.ACTION.search(assistant.normaliser(texte))) is propose
