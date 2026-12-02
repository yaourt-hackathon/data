"""API Note de tête — lit le MART et le GOLD. Aucune règle ici : tout est calculé par pipeline.py.

Règle de livraison : on ajoute des routes et des champs, on ne renomme ni ne retire rien
(l'application génère son client à partir de /openapi.json).
"""
import json
import re
import sys
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))   # discuter.py importe commun et textes_ia directement
import discuter  # noqa: E402
import assistant  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
MART = RACINE / "data/04_mart/mrt_notedetete_fct_exposition_marque.csv"
GOLD = RACINE / "data/03_gold/gld_fct_exposition_produit.csv"
EVENEMENTS = RACINE / "data/03_gold/gld_dim_evenements.csv"
COMPTES = RACINE / "data/03_gold/gld_dim_comptes.csv"
TEXTES_IA = RACINE / "data/03_gold/gld_fct_textes_ia.csv"
APPELS = RACINE / "data/04_mart/mrt_liste_appels.csv"
FICHE = RACINE / "data/04_mart/mrt_fiche_compte.csv"
TEXTES_EVENEMENT = RACINE / "data/03_gold/gld_fct_textes_evenement_ia.csv"
ECHANGES = RACINE / "data/00_sources/echanges/echanges_prevus.csv"

Niveau = Literal["probable", "possible", "indetermine", "non_detecte"]
Urgence = Literal["faible", "moyenne", "haute"]
Rincage = Literal["rince", "non_rince", "indetermine"]


class Erreur(BaseModel):
    detail: str = Field(..., examples=["Marque inconnue : xyz"])


class Sante(BaseModel):
    status: str = Field(..., examples=["ok"])
    factice: bool
    mart_present: bool
    gold_present: bool
    appels_present: bool = Field(False, description="La liste d'appels est calculée")


class MarqueResume(BaseModel):
    id: str = Field(..., description="Identifiant à passer à /exposition", examples=["florame"])
    marque: str
    nb_produits: int = Field(..., description="Produits analysables (silver)")
    nb_probable: int = Field(..., description="Produits en exposition probable")
    urgence: Urgence = Field(..., description="haute si plus de 25 % de probables, moyenne si au moins 1")


class ListeMarques(BaseModel):
    factice: bool
    date_maj: str = Field(..., examples=["2026-11-10"])
    marques: list[MarqueResume]


class Source(BaseModel):
    reglement: str = Field(..., examples=["UE 2023/1545"])
    catalogue: str = Field(..., examples=["Open Beauty Facts (ODbL)"])
    echeance_produits_en_rayon: str = Field(..., examples=["2028-07-31"])
    statut_liste_allergenes: str = Field(..., examples=["a_verifier_eurlex"])


class Produit(BaseModel):
    code_barre: str = Field(..., examples=["3516170018624"])
    nom: str
    niveau: Niveau
    substances: list[str] = Field(..., description="Allergènes de la NOUVELLE liste lus sur l'étiquette")
    anciens_allergenes: list[str] = Field(..., description="Allergènes de l'ancienne liste lus sur l'étiquette")
    type_rincage: Rincage
    motif: str = Field(..., description="Pourquoi ce niveau")
    date_fiche: str = Field(..., description="Dernière mise à jour de la fiche Open Beauty Facts")


class Exposition(BaseModel):
    factice: bool
    date_maj: str
    source: Source
    marque: str
    nb_produits: int
    nb_probable: int
    nb_possible: int
    nb_indetermine: int
    nb_non_detecte: int
    urgence: Urgence
    produits: list[Produit]


Confiance = Literal["faible", "moyenne", "bonne"]


class Evenement(BaseModel):
    evenement_id: str = Field(..., examples=["EVT-001"])
    type: str = Field(..., examples=["reglementation"])
    titre: str
    resume: str
    source_nom: str = Field(..., examples=["Règlement (UE) 2023/1545"])
    source_url: str
    date_publication: str
    date_echeance: str = Field(..., description="Vide s'il n'y a pas d'échéance")
    statut_validation: Literal["valide", "test"] = Field(..., description="« test » : événement d'essai, pas un fait réel")
    nb_comptes_a_appeler: int = Field(0, description="Comptes présents dans la liste d'appels")
    a_l_accueil: bool = Field(True, description="Faux pour un événement qu'on n'atteint que par un échange "
                                                "(Corriger, question de précision) : ne pas le montrer à l'accueil")


class ListeEvenements(BaseModel):
    date_maj: str
    evenements: list[Evenement]


class Appel(BaseModel):
    rang: int = Field(..., description="Rang dans son groupe (clients ou prospects)")
    compte_id: str = Field(..., examples=["CPT-001"])
    nom_compte: str
    statut: Literal["client", "prospect"] = Field(..., description="Fictif : inventé pour la démonstration")
    score: int = Field(..., description="5 x probable (max 10) + 2 x possible (max 10) + 30 x part de probable")
    raison_classement: str = Field(..., description="Phrase écrite par le code à partir des nombres")
    fait: str = Field(..., description="Le fait à dire au client, avec sa source")
    question: str = Field(..., description="La question à poser")
    arguments: str = Field("", description="Arguments rédigés par le LLM local et relus. Vide tant qu'aucun n'est validé")
    relances: list[str] = Field([], description="2 questions pour relancer l'échange, écrites par le LLM local et relues. "
                                                "Vide tant qu'elles ne sont pas validées. Clients seulement")
    pourquoi_client: str = Field("", description="Pourquoi appeler ce client aujourd'hui (relation et chiffres), écrit par "
                                                 "le LLM local et relu. Vide tant qu'il n'est pas validé. Clients seulement")
    origine_textes: Literal["gabarit", "llm_valide"] = Field(..., description="Origine du champ « fait ». gabarit : écrit par le code. llm_valide : écrit par le LLM local et relu par une personne. La question peut avoir une autre origine")
    modele_textes: str = Field("", description="Modèle qui a écrit le fait. Vide si gabarit", examples=["llama3.2:3b"])
    date_textes: str = Field("", description="Date où le fait a été écrit par le modèle. Vide si gabarit", examples=["2026-12-01"])
    nb_produits_analyses: int
    nb_probable: int
    nb_possible: int
    part_probable: float
    confiance: Confiance = Field(..., description="faible si moins de 10 produits analysés, bonne à partir de 20")


class ListeAppels(BaseModel):
    date_maj: str
    crm_fictif: bool = Field(..., description="Toujours vrai : les comptes et leur statut sont inventés")
    evenement: Evenement
    clients: list[Appel]
    prospects: list[Appel]


class ProduitTouche(BaseModel):
    code_barre: str
    marque: str
    nom: str
    niveau: Literal["probable", "possible"]
    elements_directs: list[str] = Field(..., description="Ingrédients visés lus sur l'étiquette")
    elements_indices: list[str] = Field(..., description="Ingrédients proches lus sur l'étiquette")
    type_rincage: Rincage
    date_fiche: str
    reference_parfum: str = Field(..., description="Référence fictive du parfum vendu pour ce produit, vide sinon")
    ingredients: str = Field("", description="L'étiquette telle qu'elle est publiée. Y surligner les elements_directs montre ce que le code a lu")


class EvenementCompte(BaseModel):
    evenement_id: str
    titre: str
    source_nom: str = Field("", description="Le texte ou l'actualité d'où vient le fait", examples=["Règlement (UE) 2023/1545"])
    source_url: str = Field("", description="À ouvrir depuis la fiche compte pour vérifier le fait")
    date_echeance: str = Field("", description="Échéance de l'événement, vide s'il n'y en a pas", examples=["2028-07-31"])
    rang: int
    score: int
    nb_probable: int = Field(0, description="Produits du compte en exposition probable pour cet événement")
    nb_possible: int = Field(0, description="Produits du compte en exposition possible pour cet événement")
    confiance: Confiance = Field("faible", description="faible sous 10 produits analysés, bonne à partir de 20")
    origine_textes: Literal["gabarit", "llm_valide"] = Field("gabarit", description="Origine du champ « fait »")
    modele_textes: str = Field("", description="Modèle qui a écrit le fait. Vide si gabarit")
    date_textes: str = Field("", description="Date où le fait a été écrit par le modèle. Vide si gabarit")
    fait: str
    question: str
    relances: list[str] = Field([], description="Comme dans la liste d'appels")
    pourquoi_client: str = Field("", description="Comme dans la liste d'appels")
    produits: list[ProduitTouche]


class Compte(BaseModel):
    date_maj: str
    crm_fictif: bool
    compte_id: str
    nom_compte: str
    statut: Literal["client", "prospect"]
    pays: str
    segment: str
    commercial: str = Field(..., description="Un code, jamais un nom de personne", examples=["KAM-01"])
    dernier_contact: str
    objet_dernier_contact: str = Field("", description="Objet du dernier échange (fictif)", examples=["brief gamme visage bio"])
    potentiel: str = Field("", description="A, B ou C. Fictif. Pour un prospect, vide pour un client")
    marques: list[str]
    nb_produits_analyses: int
    classe_ca: str = Field(..., description="A, B ou C. Fictif. Vide pour un prospect")
    nb_parfums: int = Field(..., description="Parfums vendus au compte (fictif)")
    quantite_kg_annee: int = Field(..., description="Quantité vendue la dernière année (fictif)")
    evenements: list[EvenementCompte]


class Reformulation(BaseModel):
    compris: str = Field(..., description="Commence par « Compris : »", examples=["Compris : on cherche les produits qui listent de l'huile de lavande ou de lavandin."])
    accroche: str = Field("", description="Une phrase pour l'accueil")
    ce_qui_change: str = ""
    pourquoi_maintenant: str = ""
    a_verifier: str = Field("", description="Ce que les étiquettes ne disent pas")
    ingredients: list[str] = Field([], description="Ingrédients que le code cherche vraiment, lus sur des étiquettes")


class TextesEvenement(BaseModel):
    evenement_id: str
    origine_textes: Literal["llm_valide", "aucun"] = Field(..., description="aucun : rien de relu, l'app garde son texte")
    modele_textes: str = ""
    date_textes: str = ""
    reformulation: Reformulation | None = None
    phrases_prevues: list["PhrasePrevue"] = Field([], description="Ce que le commercial peut taper ou choisir sur cet événement")


class PhrasePrevue(BaseModel):
    type_texte: Literal["correction", "evenement", "question_precision"]
    entree: str = Field(..., description="La phrase à taper, telle qu'on l'a prévue")


class Reponse(BaseModel):
    libelle: str = Field(..., examples=["Seulement la rose de Damas"])
    evenement_cible: str = Field(..., description="L'événement à ouvrir si le commercial choisit cette réponse", examples=["EVT-006"])


class Echange(BaseModel):
    evenement_id: str = Field(..., description="L'événement où l'échange commence", examples=["EVT-003"])
    type_texte: Literal["correction", "evenement", "question_precision"]
    entree: str = Field(..., description="La phrase reconnue")
    evenement_cible: str = Field("", description="L'événement à ouvrir ensuite. Vide pour une question : la cible dépend de la réponse")
    modele_textes: str
    date_textes: str
    compris: str = Field("", description="correction : la nouvelle reformulation")
    ce_qui_change: str = Field("", description="correction : ce qui change, avec les chiffres avant et après")
    titre: str = Field("", description="evenement : le titre de la fiche")
    resume: str = Field("", description="evenement : le résumé, d'après la source")
    question: str = Field("", description="question_precision : la question posée au commercial")
    reponses: list[Reponse] = Field([], description="question_precision : les réponses prévues")


class ErreurEchange(BaseModel):
    detail: str = Field(..., examples=["Phrase non prévue pour la démonstration"])
    phrases_prevues: list[PhrasePrevue]


class Tour(BaseModel):
    question: str = Field(..., max_length=300)
    reponse: str = Field(..., max_length=800)


class DemandeDiscussion(BaseModel):
    evenement_id: str = Field(..., examples=["EVT-003"])
    compte_id: str | None = Field(None, description="Vide : on parle de l'événement pour tous les clients", examples=["CPT-001"])
    question: str = Field(..., min_length=2, max_length=300, examples=["Pourquoi Florame est en tête ?"])
    historique: list[Tour] = Field([], max_length=3, description="Les derniers échanges, pour suivre la conversation")


class ReponseDiscussion(BaseModel):
    evenement_id: str
    compte_id: str
    question: str
    reponse: str = Field(..., examples=["Florame est en tête : 80 de ses 231 produits analysés sont en exposition probable."])
    statut: Literal["non_relue", "refusee", "code", "donnees"] = Field(..., description="donnees : question courante, le code répond "
                                                                     "depuis nos données (sans modèle) ; code : salutation ; "
                                                                     "refusee : la réponse du modèle n'a pas passé les contrôles ; "
                                                                     "on affiche alors « Je n'ai pas cette information dans nos données. »")
    motif: str = Field("", description="Pourquoi les contrôles ont refusé la réponse (pour l'équipe, pas pour l'écran)")
    faits_utilises: list[str] = Field([], examples=[["Classement", "Produits analysés"]])
    source_nom: str
    source_url: str
    modele: str
    avertissement: str = Field("Réponse générée en direct à partir de nos données, non relue.")


class DemandeSujet(BaseModel):
    texte: str = Field(..., min_length=2, max_length=300,
                       examples=["La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."])


class EvenementTrouve(BaseModel):
    evenement_id: str = Field(..., examples=["EVT-006"])
    titre: str
    nb_produits: int = Field(..., description="Produits en exposition probable chez les clients")
    nb_clients: int
    source_nom: str
    source_url: str


class ReponseSujet(BaseModel):
    sujet: str
    statut: Literal["trouve", "inconnu"] = Field(..., description="inconnu : aucun événement de nos données ne couvre ce sujet")
    reponse: str = Field(..., examples=["Compris : vous voulez suivre la récolte de rose de Damas. Dans nos données : …"])
    compris: str = Field("", description="La phrase de l'IA seule ; le reste de reponse (chiffres, question) est écrit par le code")
    evenements: list[EvenementTrouve] = Field([], description="Les événements trouvés, le plus précis d'abord. "
                                                              "Plusieurs : l'app propose un bouton par événement, puis POST /discussion")
    modele: str
    motif: str = Field("", description="Pourquoi la phrase du modèle a été remplacée par celle du code (pour l'équipe)")
    avertissement: str = Field("Réponse générée en direct à partir de nos données, non relue.")


AVERTISSEMENT = "Ce qui est marqué ia_non_relue est généré en direct à partir de nos données, non relu."
Origine = Literal["relu", "ia_non_relue", "code"]


class DemandeAppel(BaseModel):
    evenement_id: str = Field(..., examples=["EVT-003"])
    compte_id: str = Field(..., examples=["CPT-001"])


class EtapeAppel(BaseModel):
    etape: str = Field(..., examples=["Accroche"])
    texte: str
    origine: Origine = Field(..., description="relu : écrit par l'IA et relu ; ia_non_relue : écrit en direct ; "
                                              "code : la phrase de l'IA a été refusée, le code l'a écrite")


class Preparation(BaseModel):
    evenement_id: str
    compte_id: str
    nom_compte: str
    etapes: list[EtapeAppel] = Field(..., description="Accroche, le fait, la question, les relances, la prochaine étape")
    source_nom: str
    source_url: str
    modele: str
    motifs: dict[str, str] = Field({}, description="Pour l'équipe : pourquoi une phrase de l'IA a été remplacée")
    avertissement: str = AVERTISSEMENT


class DemandeAjuster(DemandeAppel):
    texte: str = Field(..., min_length=5, max_length=600, description="La phrase à ajuster (le fait, la question…)")
    consigne: Literal["plus_court", "plus_direct", "plus_doux", "libre"] = "plus_court"
    precision: str = Field("", max_length=150, description="Avec « libre » : ce que le commercial veut changer",
                           examples=["Mentionne le brief gamme visage"])


class Ajustement(BaseModel):
    evenement_id: str
    compte_id: str
    consigne: str
    texte_origine: str
    texte: str = Field(..., description="La nouvelle phrase ; refusée : la phrase d'origine, inchangée")
    statut: Literal["non_relue", "refusee"]
    motif: str = ""
    modele: str
    avertissement: str = AVERTISSEMENT


class DemandeCompteRendu(DemandeAppel):
    notes: str = Field(..., min_length=3, max_length=1000, examples=["ok lavande FR pr gamme visage, veut une propale, rappeler après le salon"])


class CompteRendu(BaseModel):
    evenement_id: str
    compte_id: str
    notes: str
    compte_rendu: str
    prochaine_action: str = Field("", description="Vide si l'IA n'a pas pu la proposer")
    origine: dict[str, Origine]
    ecrit_dans_crm: bool = Field(False, description="Toujours faux : rien n'est écrit dans Pegasus, le commercial copie s'il veut")
    modele: str
    motifs: dict[str, str] = {}
    avertissement: str = AVERTISSEMENT


class EtatDiscussion(BaseModel):
    disponible: bool = Field(..., examples=[False])
    modele: str = Field(..., examples=["qwen2.5:7b"])
    detail: str = Field("", description="Vide si disponible", examples=["Ollama ne répond pas sur http://127.0.0.1:11434"])


TextesEvenement.model_rebuild()


app = FastAPI(
    title="API Note de tête",
    description="Équipe 7 · Yaourt — d'un événement à une liste d'appels de clients et de prospects. "
                "Les comptes, leur statut et les ventes sont fictifs : ils s'inspirent de Pegasus, "
                "le CRM des commerciaux, et d'un export d'ERP, sans décrire aucune relation réelle. "
                "Données réelles Open Beauty Facts. Liste d'allergènes provisoire, à vérifier sur EUR-Lex. "
                "On parle d'« exposition probable », jamais de « non-conformité ».",
    version="0.7.0",
)

SOURCE = {"reglement": "UE 2023/1545", "catalogue": "Open Beauty Facts (ODbL)",
          "echeance_produits_en_rayon": "2028-07-31", "statut_liste_allergenes": "a_verifier_eurlex"}
ERREURS = {404: {"model": Erreur, "description": "Marque inconnue"},
           503: {"model": Erreur, "description": "Données absentes : lancer le pipeline"}}


def lire(chemin):
    if not chemin.exists():
        raise HTTPException(status_code=503, detail=f"Données absentes : {chemin.name}. Lancer le pipeline.")
    # Tout en texte, comme les scripts du pipeline : une case vide reste une chaîne vide,
    # et les codes-barres gardent leurs zéros. Les nombres sont convertis au moment de répondre.
    return pd.read_csv(chemin, dtype=str, keep_default_na=False, encoding="utf-8")


@app.get("/", include_in_schema=False)
def racine():
    """L'adresse de base ouvre directement Swagger."""
    return RedirectResponse("/docs")


@app.get("/health", tags=["Technique"], response_model=Sante)
def health():
    """Vérifie que l'API répond et que les données sont là."""
    return {"status": "ok", "factice": False, "mart_present": MART.exists(), "gold_present": GOLD.exists(),
            "appels_present": APPELS.exists()}


@app.get("/marques", tags=["Exposition"], response_model=ListeMarques, responses={503: ERREURS[503]})
def marques():
    """Marques suivies, triées par nombre de produits « probable »."""
    mart = lire(MART)
    lignes = [{"id": r["marque"], "marque": r["marque"], "nb_produits": int(r["nb_produits"]),
               "nb_probable": int(r["nb_probable"]), "urgence": r["urgence"]} for _, r in mart.iterrows()]
    return {"factice": False, "date_maj": str(mart["date_calcul"].iloc[0]), "marques": lignes}


@app.get("/exposition", tags=["Exposition"], response_model=Exposition, responses=ERREURS)
def exposition(marque: str = Query(..., description="Identifiant de la marque", examples=["florame"])):
    """Diagnostic d'une marque, avec chaque produit, son niveau et la substance trouvée."""
    mart, gold = lire(MART), lire(GOLD)
    ligne = mart[mart["marque"] == marque.lower()]
    if ligne.empty:
        raise HTTPException(status_code=404, detail=f"Marque inconnue : {marque}")
    m = ligne.iloc[0]
    produits = gold[gold["marque"] == marque.lower()].sort_values("nb_nouvelles", ascending=False)
    return {
        "factice": False, "date_maj": str(m["date_calcul"]), "source": SOURCE,
        "marque": m["marque"], "nb_produits": int(m["nb_produits"]), "nb_probable": int(m["nb_probable"]),
        "nb_possible": int(m["nb_possible"]), "nb_indetermine": int(m["nb_indetermine"]),
        "nb_non_detecte": int(m["nb_non_detecte"]), "urgence": m["urgence"],
        "produits": [{"code_barre": p["code"], "nom": p["nom"], "niveau": p["niveau"],
                      "substances": [s for s in p["nouvelles_substances"].split("|") if s],
                      "anciens_allergenes": [s for s in p["anciennes_substances"].split("|") if s],
                      "type_rincage": p["type_rincage"], "motif": p["motif"], "date_fiche": str(p["date_fiche"])}
                     for _, p in produits.iterrows()],
    }


def liste(cellule):
    return [x for x in str(cellule).split("|") if x]


def echanges_prevus():
    """Les phrases prévues pour la démo. Vide tant que le fichier n'existe pas."""
    if not ECHANGES.exists():
        return pd.DataFrame(columns=["evenement_id", "type_texte", "entree", "evenement_cible", "reponses"])
    return pd.read_csv(ECHANGES, dtype=str, keep_default_na=False, encoding="utf-8")


def seulement_par_echange():
    """Les événements qu'on n'ouvre qu'en répondant (Corriger, question de précision), jamais depuis l'accueil."""
    e = echanges_prevus()
    cibles = set(e["evenement_cible"]) | {r.split(">")[1] for x in e["reponses"] for r in x.split("|") if ">" in r}
    return cibles - set(e["evenement_id"]) - {""}


def evenement_json(e, appels, caches=frozenset()):
    return {"a_l_accueil": e["evenement_id"] not in caches,
            "evenement_id": e["evenement_id"], "type": e["type"], "titre": e["titre"], "resume": e["resume"],
            "source_nom": e["source_nom"], "source_url": e["source_url"], "date_publication": e["date_publication"],
            "date_echeance": e["date_echeance"], "statut_validation": e["statut_validation"],
            "nb_comptes_a_appeler": int((appels["evenement_id"] == e["evenement_id"]).sum())}


def textes_valides():
    """Textes du LLM relus par une personne : {(evenement, compte, type): ligne}. Vide tant que le fichier n'existe pas."""
    if not TEXTES_IA.exists():
        return {}
    t = pd.read_csv(TEXTES_IA, dtype=str).fillna("")
    t = t[t["statut_validation"] == "valide"]
    return {(r["evenement_id"], r["compte_id"], r["type_texte"]): r for _, r in t.iterrows()}


def a_jour(texte, a):
    """Un fait doit citer les nombres actuels de la détection, sinon il décrit un état passé.

    Les données sont recalculées plus souvent que les textes ne sont relus : sans ce contrôle,
    l'écran afficherait « 5 de vos 6 produits » alors que le compte en a 162 sur 231.
    """
    nombres = re.findall(r"\d+", texte or "")
    return str(a["nb_probable"]) in nombres and str(a["nb_produits_analyses"]) in nombres


def appel_json(a, textes):
    cle = (a["evenement_id"], a["compte_id"])
    texte = lambda t: textes[cle + (t,)]["texte"] if cle + (t,) in textes else None
    fait, question = texte("fait"), texte("question")
    if fait and not a_jour(fait, a):
        fait = None   # périmé : on retombe sur le gabarit, qui est recalculé
    ligne_fait = textes.get(cle + ("fait",)) if fait else None
    return {"rang": int(a["rang"]), "compte_id": a["compte_id"], "nom_compte": a["nom_compte"], "statut": a["statut"],
            "score": int(a["score"]), "raison_classement": a["raison_classement"],
            "fait": fait or a["fait"], "question": question or a["question"],
            "arguments": texte("arguments") or "",
            "relances": json.loads(texte("relances")) if texte("relances") else [],
            "pourquoi_client": texte("pourquoi_client") or "",
            "origine_textes": "llm_valide" if fait else "gabarit",
            "modele_textes": ligne_fait["modele"] if fait else "",
            "date_textes": ligne_fait["date_generation"] if fait else "",
            "nb_produits_analyses": int(a["nb_produits_analyses"]), "nb_probable": int(a["nb_probable"]),
            "nb_possible": int(a["nb_possible"]), "part_probable": float(a["part_probable"]), "confiance": a["confiance"]}


def date_maj(appels):
    return str(appels["date_calcul"].iloc[0]) if len(appels) else ""


ERREURS_EVT = {404: {"model": Erreur, "description": "Événement inconnu"}, 503: ERREURS[503]}
ERREURS_CPT = {404: {"model": Erreur, "description": "Compte inconnu"}, 503: ERREURS[503]}


@app.get("/evenements", tags=["Liste d'appels"], response_model=ListeEvenements, responses={503: ERREURS[503]})
def evenements():
    """Les événements calculés. Un événement n'apparaît ici qu'après validation par une personne."""
    evts, appels = lire(EVENEMENTS), lire(APPELS)
    caches = seulement_par_echange()
    return {"date_maj": date_maj(appels), "evenements": [evenement_json(e, appels, caches) for _, e in evts.iterrows()]}


@app.get("/evenements/{evenement_id}/appels", tags=["Liste d'appels"], response_model=ListeAppels, responses=ERREURS_EVT)
def appels_evenement(evenement_id: str):
    """La liste d'appels d'un événement : les clients, puis les prospects, chacun classé avec sa raison."""
    evts, appels = lire(EVENEMENTS), lire(APPELS)
    ligne = evts[evts["evenement_id"] == evenement_id.upper()]
    if ligne.empty:
        raise HTTPException(status_code=404, detail=f"Événement inconnu : {evenement_id}")
    textes = textes_valides()
    a = appels[appels["evenement_id"] == evenement_id.upper()].sort_values("rang")
    groupe = lambda g: [appel_json(r, textes) for _, r in a[a["groupe_appel"] == g].iterrows()]
    return {"date_maj": date_maj(appels), "crm_fictif": True, "evenement": evenement_json(ligne.iloc[0], appels, seulement_par_echange()),
            "clients": groupe("clients"), "prospects": groupe("prospects")}


@app.get("/comptes/{compte_id}", tags=["Liste d'appels"], response_model=Compte, responses=ERREURS_CPT)
def compte(compte_id: str):
    """La fiche d'un compte : ses marques, et pour chaque événement qui le touche, les produits concernés."""
    comptes, evts, appels, fiche = lire(COMPTES), lire(EVENEMENTS), lire(APPELS), lire(FICHE)
    ligne = comptes[comptes["compte_id"] == compte_id.upper()]
    if ligne.empty:
        raise HTTPException(status_code=404, detail=f"Compte inconnu : {compte_id}")
    c, textes = ligne.iloc[0], textes_valides()
    infos = evts.set_index("evenement_id")[["titre", "source_nom", "source_url", "date_echeance"]].to_dict("index")
    blocs = []
    for _, a in appels[appels["compte_id"] == c["compte_id"]].sort_values("evenement_id").iterrows():
        j = appel_json(a, textes)
        produits = fiche[(fiche["compte_id"] == c["compte_id"]) & (fiche["evenement_id"] == a["evenement_id"])]
        e = infos.get(a["evenement_id"], {})
        blocs.append({"evenement_id": a["evenement_id"], "titre": e.get("titre", ""),
                      "source_nom": e.get("source_nom", ""), "source_url": e.get("source_url", ""),
                      "date_echeance": e.get("date_echeance", ""), "rang": j["rang"], "score": j["score"],
                      "nb_probable": j["nb_probable"], "nb_possible": j["nb_possible"],
                      "confiance": j["confiance"], "origine_textes": j["origine_textes"],
                      "modele_textes": j["modele_textes"], "date_textes": j["date_textes"],
                      "fait": j["fait"], "question": j["question"],
                      "relances": j["relances"], "pourquoi_client": j["pourquoi_client"],
                      "produits": [{"code_barre": p["code"], "marque": p["marque"], "nom": p["nom"], "niveau": p["niveau"],
                                    "elements_directs": liste(p["elements_directs"]),
                                    "elements_indices": liste(p["elements_indices"]), "type_rincage": p["type_rincage"],
                                    "date_fiche": str(p["date_fiche"]), "reference_parfum": p["reference_parfum"],
                                    "ingredients": p.get("ingredients", "")}
                                   for _, p in produits.iterrows()]})
    return {"date_maj": date_maj(appels), "crm_fictif": True, "compte_id": c["compte_id"], "nom_compte": c["nom_compte"],
            "statut": c["statut"], "pays": c["pays"], "segment": c["segment"], "commercial": c["commercial"],
            "dernier_contact": c["dernier_contact"], "objet_dernier_contact": c.get("objet_dernier_contact", ""),
            "potentiel": c.get("potentiel", ""), "marques": liste(c["marques"]),
            "nb_produits_analyses": int(c["nb_produits_analyses"]), "classe_ca": c["classe_ca"],
            "nb_parfums": int(c["nb_parfums"]), "quantite_kg_annee": int(c["quantite_kg_annee"]), "evenements": blocs}



def normaliser_entree(texte):
    """Même règle que evenements_ia.py : sans majuscules, espaces en trop, apostrophe typographique ni point final."""
    t = str(texte).lower().replace("’", "'").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", t).strip().rstrip(".!?… ").strip()


def chez_les_clients(evenement_id, appels):
    a = appels[(appels["evenement_id"] == evenement_id) & (appels["groupe_appel"] == "clients")]
    return int(pd.to_numeric(a["nb_probable"]).sum()), len(a)


def texte_evenement_perime(r, appels):
    """Même règle que evenements_ia.perime : une reformulation ou une correction doit citer les chiffres du jour.
    Sinon une règle a changé depuis la relecture, et l'app retombe sur son propre texte."""
    if r["type_texte"] not in ("reformulation", "correction"):
        return False
    nb_produits, nb_clients = chez_les_clients(r["evenement_cible"] if r["type_texte"] == "correction" else r["evenement_id"], appels)
    attendus = {"nb_produits": nb_produits, "nb_clients": nb_clients}
    if r["type_texte"] == "correction":
        attendus = {"nb_avant": chez_les_clients(r["evenement_id"], appels)[0]} | attendus
    return json.loads(r["texte"]).get("chiffres") != attendus


def textes_evenement_valides():
    """Textes d'événement relus : {(evenement, type, entree): ligne}. Vide tant que le fichier n'existe pas."""
    if not TEXTES_EVENEMENT.exists():
        return {}
    t = pd.read_csv(TEXTES_EVENEMENT, dtype=str, keep_default_na=False, encoding="utf-8")
    t = t[t["statut_validation"] == "valide"]
    if APPELS.exists() and len(t):
        appels = lire(APPELS)
        t = t[[not texte_evenement_perime(r, appels) for _, r in t.iterrows()]]
    return {(r["evenement_id"], r["type_texte"], r["entree"]): r for _, r in t.iterrows()}


def phrases(evenement_id=None):
    e = echanges_prevus()
    if evenement_id:
        e = e[e["evenement_id"] == evenement_id]
    return [{"type_texte": r["type_texte"], "entree": r["entree"]} for _, r in e.iterrows()]


@app.get("/evenements/{evenement_id}/textes", tags=["Échanges avec l'IA"], response_model=TextesEvenement, responses=ERREURS_EVT)
def textes_evenement(evenement_id: str):
    """La reformulation de l'événement (« Compris : … »), écrite à l'avance par le LLM local et relue.
    Donne aussi les phrases que le commercial peut taper sur cet événement."""
    evts, evt = lire(EVENEMENTS), evenement_id.upper()
    if evts[evts["evenement_id"] == evt].empty:
        raise HTTPException(status_code=404, detail=f"Événement inconnu : {evenement_id}")
    r = textes_evenement_valides().get((evt, "reformulation", ""))
    if r is None:
        return {"evenement_id": evt, "origine_textes": "aucun", "phrases_prevues": phrases(evt)}
    return {"evenement_id": evt, "origine_textes": "llm_valide", "modele_textes": r["modele"],
            "date_textes": r["date_generation"], "phrases_prevues": phrases(evt),
            # « ce qui change » vient de la source, pas du modèle : on sert toujours le résumé du jour
            "reformulation": json.loads(r["texte"]) | {"ce_qui_change": evts[evts["evenement_id"] == evt].iloc[0]["resume"]}}


@app.get("/echanges", tags=["Échanges avec l'IA"], response_model=Echange,
         responses={404: {"model": ErreurEchange, "description": "Phrase non prévue, ou pas encore relue"}})
def echange(evenement_id: str = Query(..., examples=["EVT-003"]),
            type_texte: Literal["correction", "evenement", "question_precision"] = Query(..., examples=["correction"]),
            entree: str = Query(..., description="La phrase tapée ; majuscules, espaces et point final ne comptent pas",
                                examples=["Regarde seulement la lavande fine, pas le lavandin."])):
    """La réponse à une phrase du commercial : Corriger, Saisir un sujet ou question de précision.
    Seules les phrases prévues ont une réponse, écrite à l'avance et relue : rien n'est généré pendant la démo."""
    cle = (evenement_id.upper(), type_texte, normaliser_entree(entree))
    r = textes_evenement_valides().get(cle)
    if r is None:
        return JSONResponse(status_code=404, content={"detail": "Phrase non prévue pour la démonstration, ou pas encore relue",
                                                      "phrases_prevues": phrases()})
    texte = json.loads(r["texte"])
    return {"evenement_id": cle[0], "type_texte": type_texte, "entree": r["entree"], "evenement_cible": r["evenement_cible"],
            "modele_textes": r["modele"], "date_textes": r["date_generation"]} | {
        k: v for k, v in texte.items() if k in Echange.model_fields}


ERREURS_DISCUSSION = {404: {"model": Erreur, "description": "Événement inconnu, ou compte absent de sa liste d'appels"},
                      503: {"model": Erreur, "description": "Aucun modèle ne tourne : la discussion est indisponible"}}


@app.get("/discussion/disponible", tags=["Discussion (prototype)"], response_model=EtatDiscussion)
def discussion_disponible():
    """Le modèle tourne-t-il ? L'app affiche le champ « Poser une question » seulement si oui."""
    ok, detail = discuter.disponible()
    return {"disponible": ok, "modele": discuter.MODELE_DEFAUT, "detail": detail}


@app.post("/discussion", tags=["Discussion (prototype)"], response_model=ReponseDiscussion, responses=ERREURS_DISCUSSION)
def discussion(demande: DemandeDiscussion):
    """Une question libre du commercial, sur un client ou sur un événement.

    Le code construit les faits à partir du médaillon, le LLM local répond seulement avec eux, les contrôles filtrent.
    Rien n'est relu : la réponse est marquée « non relue ». Hors de la démonstration, il faut Ollama (OLLAMA_URL)."""
    for chemin in (APPELS, EVENEMENTS, COMPTES, TEXTES_IA):
        lire(chemin)   # 503 clair si les données manquent
    evenement_id = demande.evenement_id.upper()
    compte_id = demande.compte_id.upper() if demande.compte_id else None
    try:
        return discuter.repondre(discuter.donnees(), evenement_id, demande.question, compte_id,
                                 [t.model_dump() for t in demande.historique])
    except KeyError as erreur:
        raise HTTPException(status_code=404, detail=str(erreur).strip("'\""))
    except discuter.ModeleIndisponible as erreur:
        raise HTTPException(status_code=503, detail=f"Discussion indisponible : {erreur}")


@app.post("/discussion/sujet", tags=["Discussion (prototype)"], response_model=ReponseSujet,
          responses={503: ERREURS_DISCUSSION[503]})
def discussion_sujet(demande: DemandeSujet):
    """« Saisir un sujet » en direct : le code cherche les événements de nos données qui couvrent ce sujet,
    le LLM écrit le « Compris : … » et demande lequel s'il y en a plusieurs. Ensuite, la discussion continue
    sur l'événement choisi avec POST /discussion. Un sujet absent de nos données n'est pas inventé : statut « inconnu »."""
    for chemin in (APPELS, EVENEMENTS, COMPTES, TEXTES_IA):
        lire(chemin)
    try:
        return discuter.saisir_sujet(discuter.donnees(), demande.texte)
    except discuter.ModeleIndisponible as erreur:
        raise HTTPException(status_code=503, detail=f"Discussion indisponible : {erreur}")


ERREURS_ASSISTANT = {404: ERREURS_DISCUSSION[404], 503: ERREURS_DISCUSSION[503]}


def assistant_appel(fonction, demande, *args):
    """Même garde pour les 3 gestes : données présentes, compte dans la liste, modèle joignable."""
    for chemin in (APPELS, EVENEMENTS, COMPTES, TEXTES_IA):
        lire(chemin)
    try:
        return fonction(discuter.donnees(), demande.evenement_id.upper(), demande.compte_id.upper(), *args)
    except KeyError as erreur:
        raise HTTPException(status_code=404, detail=str(erreur).strip("'\""))
    except ValueError as erreur:
        raise HTTPException(status_code=422, detail=str(erreur))
    except discuter.ModeleIndisponible as erreur:
        raise HTTPException(status_code=503, detail=f"Assistant indisponible : {erreur}")


@app.post("/assistant/preparer", tags=["Assistant d'appel (prototype)"], response_model=Preparation, responses=ERREURS_ASSISTANT)
def assistant_preparer(demande: DemandeAppel):
    """« Préparer mon appel » : le déroulé de l'appel. Le fait, la question et les relances déjà relus sont repris tels quels ;
    l'IA n'écrit que l'accroche et la prochaine étape."""
    return assistant_appel(assistant.preparer, demande)


@app.post("/assistant/ajuster", tags=["Assistant d'appel (prototype)"], response_model=Ajustement, responses=ERREURS_ASSISTANT)
def assistant_ajuster(demande: DemandeAjuster):
    """« Modifier » : plus court, plus direct, plus doux, ou une consigne libre. Les chiffres et la source sont gardés ;
    si la nouvelle phrase ne passe pas les contrôles, on rend la phrase d'origine."""
    return assistant_appel(assistant.ajuster, demande, demande.texte, demande.consigne, demande.precision)


@app.post("/assistant/compte-rendu", tags=["Assistant d'appel (prototype)"], response_model=CompteRendu, responses=ERREURS_ASSISTANT)
def assistant_compte_rendu(demande: DemandeCompteRendu):
    """« Après l'appel » : les notes en vrac deviennent un compte rendu et une prochaine action. Rien n'est écrit dans le CRM."""
    return assistant_appel(assistant.compte_rendu, demande, demande.notes)
