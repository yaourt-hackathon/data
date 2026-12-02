"""DISCUSSION EN DIRECT : le commercial pose ses questions, le LLM répond à partir du médaillon.

Même principe que textes_ia.py, mais au moment de la question :
le code construit les faits (gold + mart), le modèle les met en phrases, les contrôles filtrent la réponse.
Personne ne relit avant l'affichage : chaque réponse est marquée « non relue », et une réponse
qui ne passe pas les contrôles n'est pas montrée.

    python src/discuter.py --evenement EVT-003 --compte CPT-001   discuter d'un client sur un événement
    python src/discuter.py --evenement EVT-003                     discuter de l'événement (quels clients appeler…)
    python src/discuter.py --sujet "La récolte de rose de Damas…"  saisir un sujet : on cherche l'événement, puis on discute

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
# « vous devriez », « il faut » : OBLIGATIONS (textes_ia) ne les voit pas
SPECULATION = re.compile(r"p[ée]nurie|rupture|flamb[ée]|hausse des prix|prix (vont|va) (monter|augmenter)|manque de|"
                         r"envol[ée]|explos", re.I)
PERSONNE = re.compile(r"\b(?i:mme|mlle|m\.|mr|madame|monsieur)\s+[A-ZÉ][a-zé]+")   # aucun nom de personne dans nos données
DATE = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
DATE_EN_LETTRES = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")(?:\s+(\d{4}))?\b", re.I)


def dates_en_chiffres(texte):
    """« 15 décembre 2026 » devient « 15/12/2026 » : une date écrite en lettres reste une date, pas un chiffre inventé."""
    def chiffres(m):
        date = f"{int(m.group(1)):02d}/{MOIS.index(m.group(2).lower()) + 1:02d}"
        return f"{date}/{m.group(3)}" if m.group(3) else date
    return DATE_EN_LETTRES.sub(chiffres, texte)
SALUTATION = re.compile(r"(hello|bonjour|salut|coucou|hey|bonsoir|merci( beaucoup)?|ok( merci)?|super|help|aide|aide[- ]moi|"
                        r"tu (fais|sais faire) quoi|que (peux|sais)[- ]tu faire|qu'est[- ]ce que tu (peux|sais) faire)")
TEMPS_RELATIF = re.compile(r"il y a (quelques|deux|trois|\d+)|r[ée]cemment|la semaine derni[èe]re|le mois dernier|\bhier\b|"
                           r"derni[eè]rement", re.I)
INJONCTIONS = re.compile(r"\b(devriez|devrions|il faut|il faudrait|il faudra|vous faut)\b", re.I)
NB_HISTORIQUE = 3          # on rappelle au modèle les 3 derniers échanges, pas plus
NE_SAIT_PAS = "Je n'ai pas cette information dans nos données."

CONSIGNE = """Tu réponds aux questions d'un Key Account Manager (KAM) qui prépare ses appels clients.
Tu ne connais QUE les faits ci-dessous. Ils sont calculés à partir de nos données : étiquettes des produits,
CRM fictif de démonstration, source officielle de l'événement.

Règles :
- Tu parles au KAM, ton collègue, pas au client. Dis « les produits de Florame » (le nom du compte), jamais « vos produits ».
- Si tu proposes une phrase à dire au client, mets-la entre « guillemets » : là, « vos produits » est permis.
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
    # les noms seuls : avec « Nom (lavande) », le modèle recopiait les parenthèses ; les ingrédients ont leur propre ligne
    noms = list(dict.fromkeys(p["nom"].strip() for _, p in produits.iterrows()))
    # pas de « 12 cités sur 80 » : le modèle reprenait 12 comme le nombre de produits du client
    return ("exemples : " if len(noms) > nb else "") + " ; ".join(noms[:nb])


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

    elements = sorted({e for c in pd.concat([probables["elements_directs"], possibles["elements_indices"]]) for e in c.split("|") if e})
    sans_parentheses = lambda l: re.sub(r" \([^()]*\)(?= ;|$)", "", l) if l.startswith("- Produits à citer") else l
    lignes = ["\n".join(map(sans_parentheses, faits(appel, probables, evenement, compte).splitlines())),
              f"- Ingrédients visés chez ce client : {', '.join(elements) or 'aucun'}",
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


def controler(reponse, bloc, hors_faits, min_mots=6):
    """Rend le motif de rejet, ou une chaîne vide. Mêmes garde-fous que textes_ia.py, adaptés à une réponse libre."""
    if not reponse or len(reponse) > LONGUEUR_MAX:
        return "réponse vide ou trop longue"
    if reponse != NE_SAIT_PAS and len(reponse.split()) < min_mots:
        return "réponse trop courte, sans justification"
    if INTERDITS.search(re.sub(r"pas une interdiction", "", reponse, flags=re.I)):
        return "vocabulaire interdit"
    # « obligation d'étiquetage » est dans la source de EVT-001 : un mot des faits n'est pas inventé
    if any(normaliser(m.group(0)) not in normaliser(bloc) for m in OBLIGATIONS.finditer(reponse)):
        return "invente une obligation"
    if INJONCTIONS.search(reponse):
        return "dit au client ce qu'il doit faire"
    # « pénurie » quand la source parle de prix qui s'effondrent : la spéculation de marché doit venir de la source
    if any(normaliser(m.group(0)) not in normaliser(bloc) for m in SPECULATION.finditer(reponse)):
        return "spécule sur le marché sans source"
    if PERSONNE.search(reponse):
        return "invente une personne"
    # « Composition Relax (lavande) » : le format interne des faits recopié tel quel
    ligne = re.search(r"Ingrédients visés[^:]*: (.*)", bloc)
    visés = {normaliser(i).strip() for i in ligne.group(1).split(",")} if ligne else set()
    if any(f"({x})" in bloc or normaliser(x).strip() in visés | set(hors_faits)
           for x in re.findall(r"\(([^()0-9]{3,40})\)", reponse)):
        return "recopie le format interne des faits"
    if TEMPS_RELATIF.search(reponse):   # « récemment » quand le dernier échange date de 6 semaines : on donne la date
        return "temps relatif inventé : donner la date"
    # une date est un tout : « 04/12/2025 » n'autorise pas « 12 produits » ; et une date citée doit exister dans les faits
    reponse, bloc = dates_en_chiffres(reponse), dates_en_chiffres(bloc)   # la date peut être en lettres des deux côtés
    dates_faits = DATE.findall(bloc)
    for x in DATE.findall(reponse):
        if not any(f.startswith(x) or x.startswith(f) for f in dates_faits):
            return f"date absente des faits : {x}"
    inventes = sorted(set(NOMBRES.findall(DATE.sub(" ", reponse).replace("\u202f", " "))) - nombres_autorises(DATE.sub(" ", bloc)))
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


# ---- Les questions courantes : le code répond lui-même, depuis le médaillon. Juste à chaque fois, et instantané. ----

INTENTIONS_COMPTE = [   # l'ordre compte : « que dire s'il hésite » est une relance, pas la question
    ("conformite", r"conforme|non[- ]conformite|illegal|interdit|hors la loi|en regle"),
    ("echeance", r"echeance|date limite|jusqu.a quand|delai|avant quand|a partir de quand"),
    # « il faut qu'il change de fournisseur ? » : on ne décide pas pour le client, on donne le fait et la question à lui poser
    ("conseil", r"\b(il faut|faut.il|doit.il|devrait|qu.est.ce qu.il doit|que doit|change[rz]? de fournisseur|a sa place)"),
    ("situation", r"resume|situation|en une phrase|fais.moi le point|point sur"),
    ("ingredients", r"ingredient|substance|allergene|qu.est.ce qui (pose|est vise)|pose probleme|quelles? matieres?"),
    ("relances", r"relanc|hesit|objection|s.il (dit|refuse|repond) non|pas interesse|s.il bloque|il refuse"),
    ("prochaine", r"propos|fin d.appel|prochaine etape|conclure|pour finir|suite a donner|next step"),
    ("source", r"source|d.ou (vient|ca vient)|qui (le )?dit|preuve|fiable|sur quoi tu te bases|reference officielle"),
    ("relation", r"dernier (echange|contact|rendez|appel)|relation|historique|quand (on|est-ce qu.on) (s.est|a) (parle|vu)"),
    ("produits", r"produit|citer|cite|lesquels|references|gamme"),
    ("combien", r"combien|nombre|quelle part|pourcentage|%"),
    ("classement", r"pourquoi .*(en tete|premier|classe|ce client|lui|{nom})|en tete|classement|rang|priorit|score"),
    ("question", r"quoi (lui )?dire|que dire|commenc|ouvrir|accroche|quelle question|que (lui )?demander|j.attaque"),
    ("resume", r"ce qui change|c.est quoi|explique|resume|contexte|de quoi (il|on) (s.agit|parle)|l.evenement|le sujet"),
]
INTENTIONS_EVENEMENT = [
    ("conformite", r"conforme|non[- ]conformite|illegal|interdit|hors la loi|en regle"),
    ("echeance", r"echeance|date limite|jusqu.a quand|delai|avant quand|a partir de quand"),
    ("appeler", r"qui|premier|ordre|appeler|priorit|liste|clients? (a|en) (appeler|tete)"),
    ("combien", r"combien|nombre|total"),
    ("source", r"source|d.ou (vient|ca vient)|qui (le )?dit|preuve|fiable"),
    ("resume", r"ce qui change|c.est quoi|explique|resume|contexte|de quoi|l.evenement|le sujet"),
]


# « combien », « c'est quoi », « qui » sont trop vagues seuls : « combien fait 1 plus 1 » n'est pas une question sur nos données
VAGUES = {"combien", "resume", "appeler"}
ANCRES = (r"produit|client|compte|exposi|probable|possible|touche|concerne|vise|ingredient|evenement|sujet|appel"
          r"|marque|gamme|etiquet|reglement|crise|recolte|\b(lui|il|elle|ils|ca|cela|ce client)\b")


def intention(question, compte_id, nom_compte="", titre=""):
    q = normaliser(question)
    mots_titre = [m for m in re.findall(r"[a-z]{4,}", normaliser(titre)) if m not in {"pour", "dans", "avec", "divisee"}]
    ancre = re.search(ANCRES, q) or (nom_compte and normaliser(nom_compte) in q) or any(m[:-1] in q for m in mots_titre)
    for nom, motif in (INTENTIONS_COMPTE if compte_id else INTENTIONS_EVENEMENT):
        if re.search(motif.replace("{nom}", re.escape(normaliser(nom_compte)) or "$^"), q):
            return None if nom in VAGUES and not ancre else nom
    return None


def textes_relus(d, evenement_id, compte_id):
    t = d["textes"]
    t = t[(t["evenement_id"] == evenement_id) & (t["compte_id"] == compte_id) & (t["statut_validation"] == "valide")]
    return dict(zip(t["type_texte"], t["texte"]))


def reponse_directe(d, evenement_id, question, compte_id=None):
    """Rend (texte, faits utilisés) quand la question est courante, sinon None : le modèle prendra le relais."""
    quoi = intention(question, compte_id, d["comptes"].loc[compte_id, "nom_compte"] if compte_id else "",
                     d["evenements"].loc[evenement_id, "titre"])
    if not quoi:
        return None
    ev = d["evenements"].loc[evenement_id]
    source = ev["source_nom"] + (f", {date_fr(ev['date_publication'])}" if ev["date_publication"] else "")
    appels = d["appels"][d["appels"]["evenement_id"] == evenement_id]
    if quoi == "source":
        return f"Source : {source}. {ev['resume']} Lien : {ev['source_url']}", ["Source", "Ce qui change"]
    if quoi == "echeance":
        if ev["date_echeance"]:
            return f"Échéance : {date_fr(ev['date_echeance'])} ({ev['titre']}). Source : {source}.", ["Échéance", "Source"]
        return f"Pas d'échéance réglementaire pour « {ev['titre']} » : c'est un événement de marché. Source : {source}.", ["Source"]
    if quoi == "conformite":
        nature = (" C'est une obligation d'étiquetage, pas une interdiction." if ev["type"] == "reglementation"
                  else " C'est un événement de marché, pas une règle.")
        base = ("On ne parle jamais de non-conformité : les étiquettes ne donnent pas les concentrations, "
                "on parle donc d'exposition probable ou possible." + nature)
        if not compte_id:
            return base, ["Ce qui change"]
    if not compte_id:
        clients = appels[appels["groupe_appel"] == "clients"].assign(r=lambda x: x["rang"].astype(int)).sort_values("r")
        total = sum(clients["nb_probable"].astype(int))
        if quoi == "appeler":
            ordre = ", ".join(f"{r['rang']}. {r['nom_compte']} ({r['nb_probable']} sur {r['nb_produits_analyses']})"
                              for _, r in clients.head(3).iterrows())
            return (f"Dans l'ordre : {ordre}. Le classement suit la part de produits en exposition probable chez chaque client.",
                    ["Clients à appeler, dans l'ordre"])
        if quoi == "combien":
            return f"{total} produits en exposition probable chez {len(clients)} clients.", ["Chez les clients"]
        return f"{ev['titre']} : {ev['resume']}", ["Ce qui change"]

    a = appels[appels["compte_id"] == compte_id].iloc[0]
    c = d["comptes"].loc[compte_id]
    nom, relus = a["nom_compte"], textes_relus(d, evenement_id, compte_id)
    impact = d["impact"]
    probables = impact[(impact["evenement_id"] == evenement_id) & impact["marque"].isin(c["marques"].split("|"))
                       & (impact["niveau"] == "probable")]
    if quoi == "conformite":
        return base + f" Chez {nom} : {a['nb_probable']} produits sur {a['nb_produits_analyses']} en exposition probable.", \
            ["Ce qui change", "Produits analysés"]
    if quoi == "conseil":
        return (f"Nos données ne permettent pas de décider à la place de {nom}. Ce qu'elles montrent : {a['nb_probable']} "
                f"produits sur {a['nb_produits_analyses']} en exposition probable. Le mieux est de lui poser la question : "
                f"« {relus.get('question', a['question'])} »", ["Produits analysés", "Question à poser au client"])
    if quoi == "ingredients":
        compte = pd.Series([e for x in probables["elements_directs"] for e in dict.fromkeys(x.split("|")) if e]).value_counts()
        if compte.empty:
            return None
        top = ", ".join(f"{e} ({n} produit{'s' if n > 1 else ''})" for e, n in compte.head(5).items())
        reste = f", et {len(compte) - 5} autres" if len(compte) > 5 else ""
        return (f"Chez {nom}, les ingrédients visés les plus fréquents sur les étiquettes : {top}{reste}. "
                f"{a['nb_probable']} produits sur {a['nb_produits_analyses']} en exposition probable.", ["Produits en exposition probable"])
    dernier = (f"le {date_fr(c['dernier_contact'])}" + (f" ({c['objet_dernier_contact']})" if c["objet_dernier_contact"] else "")
               if c["dernier_contact"] else "aucun échange noté")
    n = len(appels[appels["groupe_appel"] == a["groupe_appel"]])
    if quoi == "classement":
        return (f"{nom} est n°{a['rang']} sur {n} {a['groupe_appel']} à appeler : {a['raison_classement']} "
                f"Dernier échange : {dernier}.", ["Classement", "Relation"])
    if quoi in ("produits", "combien") and "possib" in normaliser(question):
        return (f"{a['nb_possible']} produit{'s' if a['nb_possible'] not in ('0', '1') else ''} de {nom} en exposition possible, "
                f"et {a['nb_probable']} en exposition probable, sur {a['nb_produits_analyses']} analysés.", ["Produits analysés"])
    if quoi in ("produits", "combien"):
        noms = [re.sub(r" \([^()]*\)$", "", x) for x in produits_a_citer(probables).split(" ; ") if x]
        a_citer = (", ".join(noms[:-1]) + f" et {noms[-1]}") if len(noms) > 1 else "".join(noms)
        possible = f" Et {a['nb_possible']} en exposition possible." if a["nb_possible"] != "0" else ""
        texte = f"{a['nb_probable']} des {a['nb_produits_analyses']} produits de {nom} sont en exposition probable.{possible}"
        return ((texte + (f" À citer en premier : {a_citer}." if a_citer else "")) if quoi == "produits" else texte,
                ["Produits analysés", "Produits à citer"])
    if quoi == "relances":
        r = json.loads(relus["relances"]) if relus.get("relances") else []
        if r:
            return "S'il hésite : " + " ou ".join(f"« {x} »" for x in r), ["Relances relues"]
        return None
    if quoi == "prochaine":
        return ("Proposez un point avec son équipe : « Voulez-vous qu'on regarde ensemble ces produits avec votre équipe "
                "technique ? »", ["Produits en exposition probable"])
    if quoi == "question":
        return f"Après le fait, posez la question : « {relus.get('question', a['question'])} »", ["Question à poser au client"]
    if quoi == "relation":
        return f"Dernier échange avec {nom} : {dernier}. Classe de CA {c['classe_ca'] or 'non renseignée'}.", ["Relation"]
    if quoi == "situation":
        noms = [re.sub(r" \([^()]*\)$", "", x) for x in produits_a_citer(probables, 1).split(" ; ") if x]
        cite = f", dont {noms[0]}" if noms else ""
        return (f"{nom} est n°{a['rang']} sur {n} pour « {ev['titre']} » : {a['nb_probable']} produits sur "
                f"{a['nb_produits_analyses']} en exposition probable{cite}. Dernier échange : {dernier}.", ["Classement", "Relation"])
    return (f"{ev['titre']} : {ev['resume']} Chez {nom} : {a['nb_probable']} produits sur {a['nb_produits_analyses']} "
            "en exposition probable.", ["Ce qui change", "Produits analysés"])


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
    if SALUTATION.fullmatch(normaliser(question).strip(" !?.,")):
        # « hello » : pas besoin du modèle, on dit ce qu'on sait faire
        nom = d["comptes"].loc[compte_id, "nom_compte"] if compte_id else ""
        sujet = f"l'appel de {nom}" if nom else "vos appels sur ce sujet"
        exemples = (f"pourquoi {nom} est en tête, quels produits citer, quoi proposer en fin d'appel" if nom
                    else "qui appeler en premier, combien de clients sont touchés, ce qui change")
        resultat |= {"reponse": f"Bonjour ! Je peux vous aider à préparer {sujet} : {exemples}.",
                     "statut": "code", "motif": "", "faits_utilises": [], "modele": ""}
        return resultat
    directe = reponse_directe(d, evenement_id, question, compte_id)
    if directe:   # question courante : le code répond depuis nos données, pas de modèle
        resultat |= {"reponse": directe[0], "statut": "donnees", "motif": "", "faits_utilises": directe[1], "modele": ""}
        journaliser(resultat)
        return resultat

    motif = ""
    for graine in (7, 8, 9):
        r = appeler(consigne, modele, graine)
        texte = re.sub(r"\s+", " ", str(r.get("reponse", ""))).strip()
        motif = controler(texte, bloc, hors_faits)
        hors_citation = re.sub(r"«[^»]*»|\"[^\"]*\"", "", texte)   # une phrase à dire au client peut dire « vos produits »
        if not motif and compte_id and re.search(r"\bvos (produits|clients|gammes?|étiquettes)\b", hors_citation, re.I):
            motif = "parle au KAM comme au client"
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


# ---- Saisir un sujet : le code trouve l'événement, l'IA reformule, puis on discute sur l'événement choisi ----

PRECIS = 5   # un événement à 5 ingrédients ou moins vise une matière précise
TITRE_VIDES = {"filiere", "francaise", "crise", "recolte", "bulgare", "divisee", "nouveaux", "nouvelles", "etiqueter"}
CONSIGNE_SUJET = """Un Key Account Manager (KAM) vient de saisir un sujet.
Écris une seule phrase qui commence par « Compris : » et dit ce qu'il veut suivre (la matière, l'événement).
- Aucun chiffre : les chiffres sont donnés à part, par le code.
- Le sujet n'est pas vérifié : n'en reprends pas les affirmations comme vraies (« vous voulez suivre… », pas « la récolte a baissé »).
- Ne parle jamais de non-conformité, d'interdiction ou de sanction. Vouvoie le KAM. En français.

Réponds en JSON : {{"compris": "Compris : ..."}}

Sujet saisi : {sujet}
Événements de nos données qui le couvrent : {titres}"""


def mots_cles(d):
    """Pour chaque événement : ses ingrédients (spécifiques) et les mots de son titre (en secours)."""
    cles = {}
    for e, ev in d["evenements"].iterrows():
        imp = d["impact"][d["impact"]["evenement_id"] == e]
        elements = {normaliser(x) for c in pd.concat([imp["elements_directs"], imp["elements_indices"]])
                    for x in c.split("|") if x and "sans espece" not in normaliser(x)}
        # singulier : « allergène » comme « allergènes » (present() accepte le s final)
        titre = {m.removesuffix("s") for m in re.findall(r"[a-z]{5,}", normaliser(ev["titre"])) if m not in TITRE_VIDES}
        cles[e] = (elements, titre)
    return cles


def trouver_evenements(d, texte):
    """Les événements que couvre le sujet saisi, les plus précis d'abord. Le code décide, pas le modèle."""
    t = normaliser(texte)
    present = lambda m: re.search(r"(?<![a-z])" + re.escape(m) + r"s?(?![a-z])", t)
    trouves = []
    for e, (elements, titre) in mots_cles(d).items():
        par_ingredient = [m for m in elements if present(m)]
        par_titre = [m for m in titre if present(m)]
        if par_ingredient or par_titre:
            precis = len(elements) <= PRECIS   # lavande, rose : peu d'ingrédients ; allergènes : 58
            score = (len(max(par_ingredient, key=len)) if par_ingredient else 0, len(par_titre))
            trouves.append((score, precis, bool(par_titre), e))
    if any(sc[0] for sc, *_ in trouves):   # un ingrédient trouvé : on ignore les rapprochements par le titre seul
        trouves = [x for x in trouves if x[0][0]]
    if any(precis for _, precis, *_ in trouves):
        # un événement précis correspond : l'événement large ne reste que si le sujet le nomme (« allergènes », « parfum »)
        trouves = [x for x in trouves if x[1] or x[2]]
    return [e for *_, e in sorted(trouves, key=lambda x: (x[1], x[0]), reverse=True)]


def resume_evenement(d, e):
    ev = d["evenements"].loc[e]
    a = d["appels"][(d["appels"]["evenement_id"] == e) & (d["appels"]["groupe_appel"] == "clients")]
    nb = sum(a["nb_probable"].astype(int))
    source = ev["source_nom"] + (f", {date_fr(ev['date_publication'])}" if ev["date_publication"] else "")
    return {"evenement_id": e, "titre": ev["titre"], "nb_produits": nb, "nb_clients": len(a),
            "source_nom": ev["source_nom"], "source_url": ev["source_url"],
            "ligne": f"{ev['titre']} (source : {source}) : {nb} produits en exposition probable chez {len(a)} clients. "
                     f"Ce qui change : {ev['resume']}"}


def saisir_sujet(d, texte, modele=MODELE_DEFAUT):
    """Le sujet tapé par le commercial -> les événements trouvés et un « Compris » contrôlé, ou « pas encore dans nos données »."""
    texte = texte.strip()
    trouves = [resume_evenement(d, e) for e in trouver_evenements(d, texte)][:3]
    resultat = {"sujet": texte, "evenements": [{k: v for k, v in r.items() if k != "ligne"} for r in trouves],
                "modele": modele, "motif": ""}
    if not trouves:
        resultat |= {"statut": "inconnu", "reponse": "Ce sujet n'est pas encore dans nos données : aucune règle de détection ne le couvre. "
                     "Il faut d'abord une règle vérifiée par une personne, avec sa source."}
        journaliser({"evenement_id": "", "compte_id": "", "question": texte, "reponse": resultat["reponse"],
                     "statut": "sujet_inconnu", "motif": "", "modele": ""})
        return resultat

    titres = " ; ".join(f"« {r['titre']} »" for r in trouves)
    bloc = f"- Sujet saisi : {texte}\n- Événements : {titres}"   # seuls chiffres permis : ceux du sujet tapé
    hors_faits = vocabulaire_hors_faits(bloc, ingredients_connus(d["impact"]))
    motif = ""
    for graine in (7, 8):
        compris = re.sub(r"\s+", " ", str(appeler(CONSIGNE_SUJET.format(sujet=texte, titres=titres), modele, graine)
                                         .get("compris", ""))).strip()
        motif = controler(compris, bloc, hors_faits) or ("" if compris.startswith("Compris") else "ne commence pas par « Compris »")
        if not motif and len(re.findall(r"[.!?](\s|$)", compris)) <= 1:
            break
        motif = motif or "plus d'une phrase"
    else:
        compris = "Compris : voici ce que nos données disent de ce sujet."
    # les chiffres et la question viennent du code : pas de chiffre juste au mauvais endroit
    choix = " ; ".join(f"« {r['titre']} » : {r['nb_produits']} produits en exposition probable chez {r['nb_clients']} clients"
                       for r in trouves)
    texte_ia = f"{compris} Dans nos données : {choix}." + (" Lequel voulez-vous ?" if len(trouves) > 1 else "")
    resultat["compris"] = compris
    resultat |= {"statut": "trouve", "reponse": texte_ia, "motif": motif if motif else ""}
    journaliser({"evenement_id": "|".join(r["evenement_id"] for r in trouves), "compte_id": "", "question": texte,
                 "reponse": texte_ia, "statut": "sujet_trouve", "motif": resultat["motif"], "modele": modele})
    return resultat


def main(argv=None):
    options = argparse.ArgumentParser(description="Discuter avec le LLM local, à partir du médaillon")
    options.add_argument("--evenement", default=None, help="ex. EVT-003")
    options.add_argument("--sujet", default=None, help="un sujet saisi : on cherche l'événement, puis on discute")
    options.add_argument("--compte", default=None, help="ex. CPT-001 ; sans compte, on parle de l'événement")
    options.add_argument("--modele", default=MODELE_DEFAUT)
    options.add_argument("--details", action="store_true", help="afficher le motif quand une réponse est refusée")
    args = options.parse_args(argv)

    d = donnees()
    if args.sujet:
        try:
            r = saisir_sujet(d, args.sujet, args.modele)
        except ModeleIndisponible as erreur:
            raise SystemExit(f"ERREUR : {erreur}.\nOuvrir l'application Ollama, puis : ollama pull {args.modele}")
        print(f"Vous > {args.sujet}\nIA   > {r['reponse']}\n")
        if r["statut"] == "inconnu":
            return 0
        for i, e in enumerate(r["evenements"], 1):
            print(f"  {i}. {e['titre']} ({e['nb_produits']} produits chez {e['nb_clients']} clients)")
        choix = input("\nVotre choix (numéro) > ").strip() if len(r["evenements"]) > 1 else "1"
        args.evenement = r["evenements"][int(choix) - 1 if choix.isdigit() and 0 < int(choix) <= len(r["evenements"]) else 0]["evenement_id"]
        print()
    if not args.evenement:
        raise SystemExit("ERREUR : donner --evenement ou --sujet")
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
        if r["statut"] == "code":
            print()
        elif r["statut"] == "donnees":
            print(f"       (tiré directement de nos données · source : {r['source_nom']})\n")
            historique.append({"question": question, "reponse": r["reponse"]})
        elif r["reponse"] == NE_SAIT_PAS:
            detail = f" · refusée : {r['motif']}" if args.details and r["motif"] else ""
            print(f"       (aucun de nos faits ne répond à cette question · source : {r['source_nom']}{detail})\n")
        else:
            base = ", ".join(r["faits_utilises"]) or "les faits"
            print(f"       (basé sur : {base} · source : {r['source_nom']} · non relue)\n")
            historique.append({"question": question, "reponse": r["reponse"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
