"""TEXTES D'ÉVÉNEMENT écrits par le LLM local, relus, puis servis par l'API (même circuit que textes_ia.py).

    python src/evenements_ia.py                      génère ce qui manque
    python src/evenements_ia.py --modele llama3.2:3b  autre modèle (qwen2.5:7b par défaut)
    python src/evenements_ia.py --relire             relecture : o = valide, n = rejete, q = quitter

Types écrits :
- reformulation      : « Compris : … », accroche, ce qui change, pourquoi maintenant, à vérifier (un par événement)
- correction         : la reformulation après la remarque du commercial (phrase prévue)
- evenement          : la fiche d'un événement saisi par le commercial (phrase prévue)
- question_precision : une question au commercial, avec des réponses prévues

Les ingrédients cherchés et les chiffres viennent du code (règles, étiquettes, liste d'appels), jamais du modèle.
Un texte « valide » ou « rejete » n'est jamais réécrit.
"""
import argparse
import json
import re
import sys

import pandas as pd

from commun import AUJOURDHUI, GOLD, MART, SILVER, SOURCES, ecrire, lire
from textes_ia import COMPTE_INGREDIENTS, INTERDITS, NOMBRES, interroger, nombres_autorises

SORTIE = GOLD / "gld_fct_textes_evenement_ia.csv"
ECHANGES = SOURCES / "echanges/echanges_prevus.csv"
COLONNES = ["evenement_id", "type_texte", "entree", "evenement_cible", "texte", "origine", "modele",
            "date_generation", "version_consigne", "statut_validation", "relu_par"]
MODELE_DEFAUT = "qwen2.5:7b"
VERSION_CONSIGNE = "e1"
FIGES = ["valide", "rejete"]
LONGUEUR_MAX = 350          # par champ : ça doit tenir sur un écran de téléphone

REGLES_COMMUNES = """Règles :
- N'emploie que les chiffres donnés. N'en invente aucun, ne compte jamais les ingrédients.
- Écris « exposition probable », jamais « non conforme », « illégal » ni « interdit ».
- Ne promets rien, ne propose aucune solution, aucun fournisseur.
- Phrases courtes, vouvoiement, vocabulaire du métier (étiquette, formule, parfum, brief, lancement).
- Réponds en français, en JSON, sans rien autour."""

CONSIGNE_REFORMULATION = """Tu aides un commercial en parfumerie à comprendre un événement avant d'appeler ses clients.
""" + REGLES_COMMUNES + """

Événement : {titre}
Résumé : {resume}
Source : {source}
Ce que le code cherche sur les étiquettes : {ingredients}
Chez les clients du commercial : {nb_produits} produits en exposition probable, chez {nb_clients} clients.

Réponds avec ces clés :
{{"compris": "une phrase qui commence par « Compris : » et dit quels produits on cherche",
  "accroche": "une phrase pour l'accueil, avec le nombre de produits",
  "ce_qui_change": "2 phrases, d'après le résumé seulement",
  "pourquoi_maintenant": "2 phrases, sans promesse",
  "a_verifier": "2 phrases : ce que les étiquettes ne disent pas"}}"""

CONSIGNE_CORRECTION = """Tu aides un commercial en parfumerie. Il corrige ta reformulation : tiens compte de sa remarque, sans la discuter.
""" + REGLES_COMMUNES + """

Ta reformulation : {compris}
Remarque du commercial : « {entree} »
Nouvelle recherche du code : {ingredients}
Chez ses clients, après correction : {nb_produits} produits en exposition probable, chez {nb_clients} clients (avant : {nb_avant} produits).

Réponds avec ces clés :
{{"compris": "une phrase qui commence par « Compris : »",
  "ce_qui_change": "une phrase qui dit ce qui change dans la recherche, avec les chiffres avant et après"}}"""

CONSIGNE_EVENEMENT = """Un commercial en parfumerie décrit une actualité. Écris la fiche de l'événement, d'après la source seulement.
""" + REGLES_COMMUNES + """

Ce qu'il a tapé : « {entree} »
Ce que dit la source ({source}) : {resume}

Réponds avec ces clés :
{{"titre": "8 mots au plus", "resume": "2 phrases, d'après la source"}}"""

CONSIGNE_PRECISION = """Un commercial en parfumerie vient de saisir une actualité. Avant de chercher chez ses clients,
pose-lui UNE question courte pour préciser la recherche. Il répondra par un de ces choix : {reponses}.
""" + REGLES_COMMUNES + """

Actualité : « {entree} »

Réponds avec cette clé : {{"question": "une question d'une ligne, qui finit par « ? »"}}"""


def normaliser_entree(texte):
    """La phrase tapée, comparée sans majuscules, espaces en trop, apostrophe typographique ni point final."""
    t = str(texte).lower().replace("’", "'").replace(" ", " ")
    return re.sub(r"\s+", " ", t).strip().rstrip(".!?… ").strip()


def ingredients_cherches(evenement_id, regles, produits, nb=8):
    """Les noms INCI réellement repérés sur les étiquettes par les motifs de l'événement, les plus fréquents d'abord."""
    vus = {}
    motifs = regles.loc[(regles["evenement_id"] == evenement_id) & (regles["role"] == "direct"), "motif_recherche"]
    for motif in motifs:
        for liste in produits["ingredients"].str.lower():
            for m in re.finditer(motif, liste):
                nom = re.sub(r"\s*\([^)]*\)", "", m.group(0)).strip().title()
                vus[nom] = vus.get(nom, 0) + 1
    return [n for n, _ in sorted(vus.items(), key=lambda x: -x[1])[:nb]]


def chez_les_clients(evenement_id, appels):
    a = appels[(appels["evenement_id"] == evenement_id) & (appels["groupe_appel"] == "clients")]
    return int(pd.to_numeric(a["nb_probable"]).sum()), len(a)


def controler_champs(textes, autorises, cles):
    """Rend le motif de rejet, ou une chaîne vide si tous les champs sont gardés."""
    for cle in cles:
        t = str(textes.get(cle, "")).strip()
        if not t or len(t) > LONGUEUR_MAX:
            return f"{cle} : texte vide ou trop long"
        if INTERDITS.search(t):
            return f"{cle} : vocabulaire interdit"
        if COMPTE_INGREDIENTS.search(t):
            return f"{cle} : invente un nombre d'ingrédients"
        inventes = sorted(set(NOMBRES.findall(t.replace(" ", " "))) - set(autorises))
        if inventes:
            return f"{cle} : chiffre absent des faits : {', '.join(inventes)}"
    return ""


def ligne(evenement_id, type_texte, texte, modele, entree="", cible=""):
    return {"evenement_id": evenement_id, "type_texte": type_texte, "entree": normaliser_entree(entree) if entree else "",
            "evenement_cible": cible, "texte": json.dumps(texte, ensure_ascii=False), "origine": "llm", "modele": modele,
            "date_generation": AUJOURDHUI, "version_consigne": VERSION_CONSIGNE, "statut_validation": "a_relire", "relu_par": ""}


def existant():
    if not SORTIE.exists():
        return pd.DataFrame(columns=COLONNES)
    return lire(SORTIE).reindex(columns=COLONNES, fill_value="")


def generer(modele):
    evenements = lire(GOLD / "gld_dim_evenements.csv").set_index("evenement_id")
    regles = lire(SILVER / "evenements/slv_ref_regles_detection.csv")
    produits = lire(SILVER / "produits/slv_msd_produits_sites_marques.csv")
    appels = lire(MART / "mrt_liste_appels.csv")
    echanges = lire(ECHANGES)
    deja = existant()
    figes = {(r.evenement_id, r.type_texte, r.entree) for r in deja.itertuples() if r.statut_validation in FIGES}
    a_relire = {(r.evenement_id, r.type_texte, r.entree) for r in deja.itertuples() if r.statut_validation == "a_relire"}
    lignes, rejets = [], []

    def a_faire(cle):
        return cle not in figes and cle not in a_relire

    # 1. une reformulation par événement calculé
    for evt_id, e in evenements.iterrows():
        if not a_faire((evt_id, "reformulation", "")):
            continue
        ingredients = ingredients_cherches(evt_id, regles, produits)
        nb_produits, nb_clients = chez_les_clients(evt_id, appels)
        bloc = f"{e['titre']} {e['resume']} {e['source_nom']} {nb_produits} {nb_clients}"
        r = interroger(CONSIGNE_REFORMULATION.format(titre=e["titre"], resume=e["resume"], source=e["source_nom"],
                                                     ingredients=", ".join(ingredients), nb_produits=nb_produits,
                                                     nb_clients=nb_clients), modele)
        cles = ["compris", "accroche", "ce_qui_change", "pourquoi_maintenant", "a_verifier"]
        motif = controler_champs(r, nombres_autorises(bloc), cles)
        if motif:
            rejets.append(f"{evt_id} reformulation : {motif}")
            continue
        texte = {c: str(r[c]).strip() for c in cles} | {"ingredients": ingredients}
        lignes.append(ligne(evt_id, "reformulation", texte, modele))
        print(f"{evt_id} reformulation : gardée")

    # 2. les échanges prévus (correction, saisie, question de précision)
    for x in echanges.to_dict("records"):
        cle = (x["evenement_id"], x["type_texte"], normaliser_entree(x["entree"]))
        if not a_faire(cle):
            continue
        e = evenements.loc[x["evenement_id"]]
        if x["type_texte"] == "correction":
            cible = x["evenement_cible"]
            nb_avant, _ = chez_les_clients(x["evenement_id"], appels)
            nb_produits, nb_clients = chez_les_clients(cible, appels)
            ingredients = ingredients_cherches(cible, regles, produits)
            # la reformulation de départ : celle écrite dans ce lot, sinon celle du fichier, sinon le périmètre
            refs = [l["texte"] for l in lignes if l["evenement_id"] == x["evenement_id"] and l["type_texte"] == "reformulation"]
            refs += list(deja.loc[(deja["evenement_id"] == x["evenement_id"]) & (deja["type_texte"] == "reformulation"), "texte"])
            compris = json.loads(refs[0])["compris"] if refs else e["perimetre"]
            r = interroger(CONSIGNE_CORRECTION.format(compris=compris, entree=x["entree"], ingredients=", ".join(ingredients),
                                                      nb_produits=nb_produits, nb_clients=nb_clients, nb_avant=nb_avant), modele)
            cles, autorises = ["compris", "ce_qui_change"], nombres_autorises(f"{nb_produits} {nb_clients} {nb_avant}")
        elif x["type_texte"] == "evenement":
            r = interroger(CONSIGNE_EVENEMENT.format(entree=x["entree"], source=e["source_nom"], resume=e["resume"]), modele)
            cles, autorises = ["titre", "resume"], nombres_autorises(f"{x['entree']} {e['resume']}")
        elif x["type_texte"] == "question_precision":
            libelles = [rep.split(">")[0] for rep in x["reponses"].split("|")]
            r = interroger(CONSIGNE_PRECISION.format(entree=x["entree"], reponses=" / ".join(libelles)), modele)
            cles, autorises = ["question"], nombres_autorises(x["entree"])
        else:
            rejets.append(f"{cle} : type inconnu")
            continue
        motif = controler_champs(r, autorises, cles)
        if motif:
            rejets.append(f"{x['evenement_id']} {x['type_texte']} : {motif}")
            continue
        texte = {c: str(r[c]).strip() for c in cles}
        if x["type_texte"] == "question_precision":   # les réponses sont fixées par nous, pas par le modèle
            texte["reponses"] = [{"libelle": rep.split(">")[0], "evenement_cible": rep.split(">")[1]} for rep in x["reponses"].split("|")]
        lignes.append(ligne(x["evenement_id"], x["type_texte"], texte, modele, x["entree"], x["evenement_cible"]))
        print(f"{x['evenement_id']} {x['type_texte']} : gardé")

    sortie = pd.concat([deja, pd.DataFrame(lignes, columns=COLONNES)], ignore_index=True)
    sortie = sortie.drop_duplicates(subset=["evenement_id", "type_texte", "entree"], keep="last")
    ecrire(sortie[COLONNES], SORTIE)
    print(f"\n{len(lignes)} textes générés, {len(rejets)} refusés par les contrôles")
    for r in rejets:
        print("  refusé :", r)
    return 0


def relire():
    textes = existant()
    a_voir = textes.index[textes["statut_validation"] == "a_relire"]
    if not len(a_voir):
        print("Tout est déjà relu.")
        return 0
    initiales = input("Tes initiales : ").strip() or "?"
    for numero, i in enumerate(a_voir, start=1):
        r = textes.loc[i]
        print("─" * 78)
        print(f"{numero}/{len(a_voir)}  {r['evenement_id']} · {r['type_texte']}" + (f" · « {r['entree']} »" if r["entree"] else ""))
        for cle, valeur in json.loads(r["texte"]).items():
            print(f"  {cle} : {valeur}")
        reponse = input("o / n / Entrée / q > ").strip().lower()
        if reponse == "q":
            break
        if reponse in ("o", "n"):
            textes.loc[i, "statut_validation"] = "valide" if reponse == "o" else "rejete"
            textes.loc[i, "relu_par"] = initiales
    ecrire(textes[COLONNES], SORTIE)
    print(f"\nEn tout : {int((textes['statut_validation'] == 'valide').sum())} valides, "
          f"{int((textes['statut_validation'] == 'a_relire').sum())} encore à relire.")
    return 0


def main(argv=None):
    options = argparse.ArgumentParser(description="Textes d'événement écrits par le LLM local")
    options.add_argument("--modele", default=MODELE_DEFAUT)
    options.add_argument("--relire", action="store_true", help="relire les textes « a_relire »")
    args = options.parse_args(argv)
    return relire() if args.relire else generer(args.modele)


if __name__ == "__main__":
    sys.exit(main())
