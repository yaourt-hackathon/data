"""DISCUSSION EN DIRECT : le commercial pose ses questions, le LLM répond à partir du médaillon.

Même principe que textes_ia.py, mais au moment de la question :
le code construit les faits (gold + mart), le modèle les met en phrases, les contrôles filtrent la réponse.
Personne ne relit avant l'affichage : chaque réponse est marquée « non relue », et une réponse
qui ne passe pas les contrôles n'est pas montrée.

    python src/discuter.py --evenement EVT-003 --compte CPT-001   discuter d'un client sur un événement
    python src/discuter.py --evenement EVT-003                     discuter de l'événement (quels clients appeler…)

Hors démo : il faut Ollama qui tourne (OLLAMA_URL, voir .env.example). L'API expose la même chose sur POST /discussion.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd

from commun import GOLD, MART, RACINE, lire, normaliser
from textes_ia import (INTERDITS, MODELE_DEFAUT, NOMBRES, OBLIGATIONS, OLLAMA, TEMPERATURE, date_fr, faits,
                       nombres_autorises, produits_a_citer, relation, vocabulaire_hors_faits)

LONGUEUR_MAX = 700
NB_HISTORIQUE = 3          # on rappelle au modèle les 3 derniers échanges, pas plus
NE_SAIT_PAS = "Je n'ai pas cette information dans nos données."

CONSIGNE = """Tu réponds aux questions d'un Key Account Manager (KAM) qui prépare ses appels clients.
Tu ne connais QUE les faits ci-dessous. Ils sont calculés à partir de nos données : étiquettes des produits,
CRM fictif de démonstration, source officielle de l'événement.

Règles :
- Réponds uniquement avec les faits. Si la réponse n'y est pas, écris exactement : « {ne_sait_pas} »
- N'emploie que les chiffres des faits. Ne calcule rien, sauf un pourcentage.
- N'ajoute aucune connaissance générale : pas de prix, de pénurie, de météo, d'autre marque ou d'autre client.
- Ne parle jamais de non-conformité, d'interdiction ou de sanction. Dis « exposition probable » ou « exposition possible ».
- Ne dis pas au client ce qu'il doit faire : tu peux proposer une question à lui poser.
- Justifie toujours ta réponse avec le fait ou le chiffre qui la porte (ex. « Florame : 80 produits sur 231 »).
- Pour une liste de produits, donne le nombre total puis cite quelques noms, sans annoncer combien tu en cites.
- Vouvoie le KAM. 3 phrases au plus, en français.

Réponds en JSON, par exemple :
{{"reponse": "Appelez d'abord le client classé 1 : il a le plus de produits en exposition probable (N sur M). Ensuite le client classé 2.", "faits_utilises": ["Clients à appeler, dans l'ordre"]}}
Dans faits_utilises, mets les noms des lignes de faits que tu as utilisées (le mot avant les deux-points).

Faits :
{faits}

Échanges précédents :
{historique}

Question du KAM : {question}"""


# Journal des questions : sert à voir ce qui est refusé et à améliorer la consigne. Jamais versionné (.gitignore).
JOURNAL = Path(os.environ.get("JOURNAL_DISCUSSION", RACINE / "data/journal/discussions.csv"))
COLONNES_JOURNAL = ["horodatage", "evenement_id", "compte_id", "question", "reponse", "statut", "motif", "modele"]


class ModeleIndisponible(Exception):
    """Ollama ne répond pas : pas de discussion possible (c'est le cas dans Docker)."""


def donnees():
    """Tout ce qu'il faut pour construire les faits, lu une fois."""
    return {"appels": lire(MART / "mrt_liste_appels.csv"),
            "impact": lire(GOLD / "gld_fct_impact_produit.csv"),
            "evenements": lire(GOLD / "gld_dim_evenements.csv").set_index("evenement_id"),
            "comptes": lire(GOLD / "gld_dim_comptes.csv").set_index("compte_id"),
            "textes": lire(GOLD / "gld_fct_textes_ia.csv")}


def ingredients_connus(impact):
    """Tous les ingrédients visés, pris dans le gold (l'image Docker n'a pas le silver)."""
    cellules = pd.concat([impact["elements_directs"], impact["elements_indices"]])
    return sorted({normaliser(e) for c in cellules for e in c.split("|") if e})


def liste_produits(produits, nb=12):
    """Les produits d'un niveau, avec leurs ingrédients visés ; au-delà de nb, on dit combien il en reste."""
    if produits.empty:
        return "aucun"
    noms = [f"{p['nom'].strip()} ({', '.join(e for e in p['elements_directs'].split('|') if e) or p['elements_indices'].replace('|', ', ')})"
            for _, p in produits.iterrows()]
    debut = f"{nb} cités sur {len(noms)} : " if len(noms) > nb else ""
    return debut + " ; ".join(noms[:nb])


def faits_compte(d, evenement_id, compte_id):
    """Les faits d'un client sur un événement : ceux de textes_ia.py, plus le classement et les produits."""
    appels, evenement = d["appels"], d["evenements"].loc[evenement_id]
    ligne = appels[(appels["evenement_id"] == evenement_id) & (appels["compte_id"] == compte_id)]
    if ligne.empty:
        raise KeyError(f"{compte_id} n'est pas dans la liste d'appels de {evenement_id}")
    appel = ligne.iloc[0].to_dict()
    compte = d["comptes"].loc[compte_id].to_dict() if compte_id in d["comptes"].index else None
    marques = compte["marques"].split("|") if compte else []
    impact = d["impact"][(d["impact"]["evenement_id"] == evenement_id) & d["impact"]["marque"].isin(marques)]
    probables, possibles = impact[impact["niveau"] == "probable"], impact[impact["niveau"] == "possible"]
    groupe = appels[(appels["evenement_id"] == evenement_id) & (appels["groupe_appel"] == appel["groupe_appel"])]

    lignes = [faits(appel, probables, evenement, compte),
              f"- Ce qui change : {evenement['resume']}",
              f"- Classement : rang {appel['rang']} sur {len(groupe)} {appel['groupe_appel']}, score {appel['score']}. "
              f"Raison : {appel['raison_classement']}",
              f"- Produits en exposition probable : {liste_produits(probables)}",
              f"- Produits en exposition possible : {liste_produits(possibles)}"]
    t = d["textes"]
    relu = t[(t["evenement_id"] == evenement_id) & (t["compte_id"] == compte_id)
             & (t["type_texte"] == "pourquoi_client") & (t["statut_validation"] == "valide")]
    if not relu.empty:
        lignes.append(f"- Pourquoi ce client : {relu.iloc[0]['texte']}")
    return "\n".join(lignes)


def faits_evenement(d, evenement_id):
    """Les faits d'un événement pour tous les clients : de quoi répondre à « qui j'appelle en premier ? »."""
    evenement = d["evenements"].loc[evenement_id]
    a = d["appels"][d["appels"]["evenement_id"] == evenement_id].copy()
    a["rang_n"] = a["rang"].astype(int)
    clients = a[a["groupe_appel"] == "clients"].sort_values("rang_n")
    source = evenement["source_nom"] + (f", {date_fr(evenement['date_publication'])}" if evenement["date_publication"] else "")
    lignes = [f"- Événement : {evenement['titre']}",
              f"- Source : {source}",
              f"- Ce qui change : {evenement['resume']}",
              f"- Chez les clients : {sum(clients['nb_probable'].astype(int))} produits en exposition probable, "
              f"chez {len(clients)} clients",
              "- Clients à appeler, dans l'ordre : " + " ; ".join(
                  f"{r['rang']}. {r['nom_compte']} ({r['nb_probable']} {'produit' if r['nb_probable'] == '1' else 'produits'} "
                  f"en exposition probable sur {r['nb_produits_analyses']})"
                  for _, r in clients.iterrows()),
              f"- Question à poser aux clients : {evenement['question_type']}"]
    if evenement["date_echeance"]:
        lignes.append(f"- Échéance : {date_fr(evenement['date_echeance'])}")
    return "\n".join(lignes)


def controler(reponse, bloc, hors_faits):
    """Rend le motif de rejet, ou une chaîne vide. Mêmes garde-fous que textes_ia.py, adaptés à une réponse libre."""
    if not reponse or len(reponse) > LONGUEUR_MAX:
        return "réponse vide ou trop longue"
    if reponse != NE_SAIT_PAS and len(reponse.split()) < 6:
        return "réponse trop courte, sans justification"
    if INTERDITS.search(re.sub(r"pas une interdiction", "", reponse, flags=re.I)):
        return "vocabulaire interdit"
    # « obligation d'étiquetage » est dans la source de EVT-001 : un mot des faits n'est pas inventé
    if any(normaliser(m.group(0)) not in normaliser(bloc) for m in OBLIGATIONS.finditer(reponse)):
        return "invente une obligation"
    inventes = sorted(set(NOMBRES.findall(reponse.replace(" ", " "))) - nombres_autorises(bloc))
    if inventes:
        return f"chiffre absent des faits : {', '.join(inventes)}"
    propre = normaliser(reponse)
    ajoutes = [i for i in hors_faits if re.search(r"(?<![a-z])" + re.escape(i) + r"(?![a-z])", propre)]
    if ajoutes:
        return f"ingrédient absent des faits : {ajoutes[0]}"
    return ""


def appeler(consigne, modele, graine):
    """Un appel à Ollama. Lève ModeleIndisponible au lieu de quitter : l'API doit pouvoir répondre 503."""
    corps = json.dumps({"model": modele, "prompt": consigne, "stream": False, "format": "json",
                        "options": {"temperature": TEMPERATURE, "seed": graine, "num_predict": 400}}).encode()
    requete = urllib.request.Request(OLLAMA, data=corps, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(requete, timeout=120) as r:
            brut = json.loads(r.read())["response"]
    except (urllib.error.URLError, OSError) as erreur:
        raise ModeleIndisponible(f"Ollama ne répond pas sur {OLLAMA} ({erreur})")
    try:
        return json.loads(brut)
    except json.JSONDecodeError:
        return {}


def disponible(modele=MODELE_DEFAUT):
    """Le modèle tourne-t-il, et est-il téléchargé ? Réponse rapide : l'app s'en sert pour afficher ou cacher le champ."""
    adresse = OLLAMA.rsplit("/api/", 1)[0] + "/api/tags"
    try:
        with urllib.request.urlopen(adresse, timeout=1) as r:
            modeles = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return False, f"Ollama ne répond pas sur {adresse.rsplit('/api/', 1)[0]}"
    if modele not in modeles:
        return False, f"Modèle {modele} absent : ollama pull {modele}"
    return True, ""


def journaliser(resultat):
    """Garde la trace de l'échange. Au mieux : si le dossier n'est pas accessible (Docker en lecture seule), on continue."""
    ligne = {"horodatage": datetime.now().isoformat(timespec="seconds")} | {c: resultat.get(c, "") for c in COLONNES_JOURNAL[1:]}
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame([ligne], columns=COLONNES_JOURNAL).to_csv(
            JOURNAL, mode="a", header=not JOURNAL.exists(), index=False, encoding="utf-8", lineterminator="\n")
    except OSError:
        pass


def repondre(d, evenement_id, question, compte_id=None, historique=(), modele=MODELE_DEFAUT):
    """Une question -> une réponse contrôlée. Deux essais ; si les deux sont refusés, on ne montre rien d'inventé."""
    if evenement_id not in d["evenements"].index:
        raise KeyError(f"Événement inconnu : {evenement_id}")
    bloc = faits_compte(d, evenement_id, compte_id) if compte_id else faits_evenement(d, evenement_id)
    hors_faits = vocabulaire_hors_faits(bloc, ingredients_connus(d["impact"]))
    passe = "\n".join(f"KAM : {h['question']}\nToi : {h['reponse']}" for h in list(historique)[-NB_HISTORIQUE:]) or "aucun"
    consigne = CONSIGNE.format(ne_sait_pas=NE_SAIT_PAS, faits=bloc, historique=passe, question=question.strip())
    etiquettes = {l[2:].split(" :")[0] for l in bloc.splitlines() if l.startswith("- ")}
    evenement = d["evenements"].loc[evenement_id]
    resultat = {"evenement_id": evenement_id, "compte_id": compte_id or "", "question": question.strip(),
                "modele": modele, "source_nom": evenement["source_nom"], "source_url": evenement["source_url"]}

    motif = ""
    for graine in (7, 8):
        r = appeler(consigne, modele, graine)
        texte = re.sub(r"\s+", " ", str(r.get("reponse", ""))).strip()
        motif = controler(texte, bloc, hors_faits)
        if not motif:
            utilises = [f for f in (r.get("faits_utilises") or []) if isinstance(f, str) and f in etiquettes]
            if texte == NE_SAIT_PAS:
                utilises = []   # rien trouvé : il n'a utilisé aucun fait
            resultat |= {"reponse": texte, "statut": "non_relue", "motif": "", "faits_utilises": utilises}
            break
    else:
        # réponse refusée : pour le commercial, c'est la même chose qu'une information absente de nos données
        resultat |= {"reponse": NE_SAIT_PAS, "statut": "refusee", "motif": motif, "faits_utilises": []}
    journaliser(resultat)
    return resultat


def main(argv=None):
    options = argparse.ArgumentParser(description="Discuter avec le LLM local, à partir du médaillon")
    options.add_argument("--evenement", required=True, help="ex. EVT-003")
    options.add_argument("--compte", default=None, help="ex. CPT-001 ; sans compte, on parle de l'événement")
    options.add_argument("--modele", default=MODELE_DEFAUT)
    options.add_argument("--details", action="store_true", help="afficher le motif quand une réponse est refusée")
    args = options.parse_args(argv)

    d = donnees()
    evenement_id, compte_id = args.evenement.upper(), args.compte.upper() if args.compte else None
    try:
        bloc = faits_compte(d, evenement_id, compte_id) if compte_id else faits_evenement(d, evenement_id)
    except KeyError as erreur:
        raise SystemExit(f"ERREUR : {erreur}")
    sujet = d["evenements"].loc[evenement_id, "titre"] + (f" × {d['comptes'].loc[compte_id, 'nom_compte']}" if compte_id else "")
    print(f"Discussion : {sujet}")
    print("Réponses générées en direct à partir de nos données, non relues. "
          "« faits » pour voir ce que le modèle sait, « q » pour quitter.\n")

    historique = []
    while True:
        try:
            question = input("Vous > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in ("q", "quit", "exit"):
            break
        if question.lower() == "faits":
            print(bloc + "\n")
            continue
        if not question:
            continue
        try:
            r = repondre(d, evenement_id, question, compte_id, historique, args.modele)
        except ModeleIndisponible as erreur:
            raise SystemExit(f"ERREUR : {erreur}.\nOuvrir l'application Ollama, puis : ollama pull {args.modele}")
        print(f"IA   > {r['reponse']}")
        if r["reponse"] == NE_SAIT_PAS:
            detail = f" · refusée : {r['motif']}" if args.details and r["motif"] else ""
            print(f"       (aucun de nos faits ne répond à cette question · source : {r['source_nom']}{detail})\n")
        else:
            base = ", ".join(r["faits_utilises"]) or "les faits"
            print(f"       (basé sur : {base} · source : {r['source_nom']} · non relue)\n")
            historique.append({"question": question, "reponse": r["reponse"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
