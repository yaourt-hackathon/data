"""TEXTES DU LLM LOCAL : reformule le fait, la question et les arguments de chaque ligne d'appel.

Le LLM n'invente rien : il reçoit des faits déjà calculés et les met en phrases.
Chaque texte est contrôlé avant d'être gardé, puis relu par une personne avant d'être affiché.

    python src/textes_ia.py                      génère ce qui manque, avec le modèle par défaut
    python src/textes_ia.py --modele qwen2.5:7b  avec un autre modèle
    python src/textes_ia.py --limite 2           seulement les 2 premières lignes (pour essayer)
    python src/textes_ia.py --rejouer            refait aussi les textes déjà générés mais pas encore relus

Les arguments ne sont pas générés par défaut (--arguments pour les demander) : le modèle y glisse des promesses
que la donnée ne porte pas. Le gabarit du code reste affiché à leur place.

Jamais lancé par pipeline.py : le LLM tourne en local, par lot, quand on le décide.
Un texte déjà marqué « valide » ou « rejete » par une personne n'est jamais réécrit.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

import pandas as pd

from commun import AUJOURDHUI, GOLD, MART, SILVER, ecrire, lire, normaliser

SORTIE = GOLD / "gld_fct_textes_ia.csv"
COLONNES = ["evenement_id", "compte_id", "type_texte", "texte", "origine", "modele",
            "date_generation", "statut_validation", "relu_par", "version_consigne"]
TYPES = ["fait", "question", "relances", "pourquoi_client", "arguments"]
PAR_DEFAUT = ["fait", "question", "relances", "pourquoi_client"]   # les arguments promettent : au commercial de les écrire
PROSPECTS = ["fait", "question"]      # l'app ne montre que les clients : pas besoin du reste pour un prospect
FIGES = ["valide", "rejete"]          # décidés par une personne : on n'y touche plus

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/generate"   # voir .env.example
MODELE_DEFAUT = "qwen2.5:7b"          # le meilleur au benchmark v0.2 (Abdo) ; llama3.2:3b en secours
VERSION_CONSIGNE = "v3.2"   # à changer dès qu'on touche à CONSIGNE ; v3.1 : plus de liste globale d'ingrédients ; v3.2 : relances ancrées
TEMPERATURE = 0.1                     # on veut la même phrase à chaque fois, pas de la créativité
LONGUEUR_MAX = 450
# Vocabulaire que le modèle ne doit jamais employer : aucune de ces notions n'est dans les faits.
INTERDITS = re.compile(r"non[ -]conform|ill[ée]gal|interdit|sanction|amende|rappel produit|retrait du march", re.I)
OBLIGATIONS = re.compile(r"\b(doit|doive|devez|devra|obligatoire|obligation|exigence|impose|recommand|conseill|nous vous aid)", re.I)
COMPTE_INGREDIENTS = re.compile(r"\b\d+\s+(ingr[ée]dients?|allerg[èe]nes?)", re.I)
DUREES = re.compile(r"\b\d+\s*(an|ans|mois|semaine|semaines|jour|jours)\b", re.I)
NOMBRES = re.compile(r"\d+(?:[.,]\d+)?")

CONSIGNE = """Tu aides un Key Account Manager (KAM) à préparer l'appel d'un de ses clients. Tu reformules des faits déjà établis.

Règles :
- Pour chaque produit, ne cite que les ingrédients écrits entre parenthèses après lui, jamais ceux d'un autre produit.
- N'emploie que les chiffres, les produits et les ingrédients de la liste de faits. N'en invente aucun.
- Le « fait » cite d'abord un ou deux produits par leur nom et leurs ingrédients visés, puis le nombre de produits
  en exposition probable et le nombre de produits analysés, et finit par « Source : » suivi de la source et de sa date.
- Un seul chiffre par idée, et dis toujours ce qu'il compte. Ne compte jamais les ingrédients.
- Les ingrédients visés concernent les produits en exposition probable, jamais ceux en exposition possible.
- La « question » porte sur le besoin du client, tient en une ligne et finit par « ? ». Jamais sur ses fournisseurs, ses ventes ou ses concurrents.
- « relances » : 2 questions courtes pour relancer l'échange, chacune finit par « ? ». Elles sont propres à ce client :
  la première part d'un des « Angles pour les relances », la seconde du dernier échange ou d'un produit cité.
  Chaque relance nomme un produit, un ingrédient ou le sujet du dernier échange. Jamais de question passe-partout
  (« Qui décide… », « Par quel produit commencer… »).
- « pourquoi_client » : 2 phrases au plus, d'après la relation et les chiffres : pourquoi l'appeler aujourd'hui.
- N'écris jamais qu'une entreprise doit faire quelque chose, n'invente aucun délai, ne promets rien.
- Écris « exposition probable », jamais « non conforme », « illégal » ni « interdit ». Vouvoie.
- Réponds en français, en JSON, sans rien autour.

Exemple. Faits :
- Compte : Dupont (client, relation fictive pour la démonstration)
- Relation : client, classe de CA B, dernier échange le 02/09/2026 (brief gamme corps)
- Événement : Nouveaux allergènes de parfum à étiqueter
- Source : texte officiel (exemple), 01/03/2026
- Produits analysés : 4. En exposition probable : 3. En exposition possible : 1.
- Produits à citer : Crème Douceur (citronnellol, géraniol) ; Lait Fraîcheur (géraniol)
- Question à poser au client : Compléter l'étiquette ou revoir le parfum ?
- Angles pour les relances : mise à jour des étiquettes ; reformulation sans l'ingrédient ; calendrier des lancements

Réponse :
{{"fait": "Votre Crème Douceur liste du citronnellol et du géraniol, des ingrédients visés. 3 de vos 4 produits analysés sont en exposition probable. Source : texte officiel (exemple), 01/03/2026.", "question": "Pour votre Crème Douceur, préférez-vous compléter l'étiquette ou revoir le parfum ?", "relances": ["Faut-il prévoir une version de la Crème Douceur sans géraniol ?", "Le brief gamme corps intègre-t-il déjà les nouvelles étiquettes ?"], "pourquoi_client": "3 de ses 4 produits analysés sont en exposition probable. Le dernier échange date du 02/09/2026, pour un brief gamme corps."}}

À toi. Faits :
{faits}

Réponse :"""


def date_fr(texte):
    return f"{texte[8:10]}/{texte[5:7]}/{texte[:4]}" if len(texte) == 10 else texte


def produits_a_citer(produits, nb=3):
    """Les produits les plus parlants : ceux dont le nom contient un ingrédient visé d'abord, puis les plus touchés."""
    if produits.empty or "nom" not in produits:
        return ""
    choix = []
    for nom, cellule, nb_directs in zip(produits["nom"], produits["elements_directs"],
                                        produits.get("nb_directs", pd.Series(0, index=produits.index))):
        elements = [e for e in cellule.split("|") if e]
        dans_le_nom = [e for e in elements if normaliser(e)[:5] in normaliser(nom)]
        elements = dans_le_nom + [e for e in elements if e not in dans_le_nom]   # l'ingrédient du nom en premier
        choix.append((bool(dans_le_nom), pd.to_numeric(nb_directs, errors="coerce") or 0, nom.strip(), elements[:3]))
    choix = sorted(choix, key=lambda c: (c[0], c[1]), reverse=True)
    vus, lignes = set(), []
    for _, _, nom, elements in choix:
        if nom not in vus and len(lignes) < nb:
            vus.add(nom)
            lignes.append(f"{nom} ({', '.join(elements)})")
    return " ; ".join(lignes)


def relation(compte):
    """La relation, prise dans le CRM fictif : de quoi écrire « pourquoi ce client »."""
    if compte is None:
        return "inconnue"
    taille = f"classe de CA {compte.get('classe_ca')}" if compte.get("classe_ca") else (
        f"potentiel {compte.get('potentiel')}" if compte.get("potentiel") else "taille non renseignée")
    if compte.get("dernier_contact"):
        objet = f" ({compte.get('objet_dernier_contact')})" if compte.get("objet_dernier_contact") else ""
        contact = f"dernier échange le {date_fr(compte['dernier_contact'])}{objet}"
    else:
        contact = "aucun échange noté"
    return f"{compte.get('statut', '')}, {taille}, {contact}"


ANGLES = {
    "reglementation": "mise à jour des étiquettes ; reformulation sans l'ingrédient ; calendrier des lancements ; stock d'étiquettes",
    "matiere_premiere": "origine et traçabilité ; disponibilité et prix de la matière première ; ingrédient de remplacement ; "
                        "volumes des prochaines productions",
}
MOTS_VIDES = {"votre", "vous", "pour", "avec", "dans", "chez", "sans", "plus", "sont", "elle", "quel", "deux", "nouveaux",
              "nouvelles", "filiere", "francaise", "divisee", "recolte", "client", "classe", "dernier", "echange"}
PASSE_PARTOUT = re.compile(r"qui d[ée]cide|processus de d[ée]cision|par quel produit|quel produit (souhaitez|voulez)|formulaire", re.I)


def ancres(bloc):
    """Les mots auxquels une relance doit se rattacher : produits, ingrédients, sujet, dernier échange."""
    lignes = [l for l in bloc.splitlines() if l.startswith(("- Produits à citer", "- Événement", "- Relation"))]
    return {normaliser(m)[:5] for l in lignes for m in re.findall(r"[A-Za-zÀ-ÿ]{4,}", l.split(":", 1)[-1])
            if normaliser(m) not in MOTS_VIDES}


def faits(appel, produits, evenement, compte=None):
    """Le bloc de faits envoyé au modèle. Rien d'autre ne doit entrer dans le texte."""
    source = evenement["source_nom"] + (f", {date_fr(evenement['date_publication'])}" if evenement.get("date_publication") else "")
    lignes = [
        f"- Compte : {appel['nom_compte']} ({appel['statut']}, relation fictive pour la démonstration)",
        f"- Relation : {relation(compte)}",
        f"- Événement : {evenement['titre']}",
        f"- Source : {source}",
        f"- Produits analysés : {appel['nb_produits_analyses']}. "
        f"En exposition probable : {appel['nb_probable']}. En exposition possible : {appel['nb_possible']}.",
        f"- Produits à citer : {produits_a_citer(produits) or 'aucun'}",
        f"- Question à poser au client : {evenement['question_type']}",
        f"- Angles pour les relances : {ANGLES.get(evenement.get('type', ''), ANGLES['matiere_premiere'])}",
    ]
    if evenement["date_echeance"]:
        lignes.append(f"- Échéance : {date_fr(evenement['date_echeance'])}")
    return "\n".join(lignes)


def nombres_autorises(bloc):
    """Tous les nombres lisibles dans les faits, plus le pourcentage qu'on accepte de voir calculé."""
    autorises = set(NOMBRES.findall(bloc.replace(" ", "")))
    nb = re.search(r"Produits analysés : (\d+)\. En exposition probable : (\d+)", bloc)
    if nb:
        n, p = int(nb.group(1)), int(nb.group(2))
        if n:
            autorises |= {str(round(100 * p / n)), str(round(100 * p / n, 1)).replace(".", ",")}
    return autorises


def vocabulaire_hors_faits(bloc, tous_ingredients):
    """Les ingrédients connus du référentiel qui ne sont PAS sur les étiquettes de ce compte."""
    cites = normaliser(bloc)
    return sorted({i for i in tous_ingredients if i and i not in cites}, key=len, reverse=True)


def controler(texte, autorises, type_texte="fait", obligatoires=(), hors_faits=(), mots_ancres=None):
    """Rend le motif de rejet, ou une chaîne vide si le texte est gardé."""
    if not texte or len(texte) > LONGUEUR_MAX:
        return "texte vide ou trop long"
    if INTERDITS.search(texte):
        return "vocabulaire interdit"
    # dans une relance, « Doit-on… ? » est une question au client, pas une obligation qu'on lui impose
    sans_questions = re.sub(r"\b(doit-on|doit-il|doit-elle|devez-vous|faut-il)\b", "", texte, flags=re.I) if type_texte == "relances" else texte
    if OBLIGATIONS.search(sans_questions):
        return "invente une obligation"
    if DUREES.search(texte):
        return "invente un délai"
    if COMPTE_INGREDIENTS.search(texte):
        return "invente un nombre d'ingrédients"
    inventes = sorted(set(NOMBRES.findall(texte.replace("\u202f", " "))) - set(autorises))
    if inventes:
        return f"chiffre absent des faits : {', '.join(inventes)}"
    propre = normaliser(texte)
    ajoutes = [i for i in hors_faits if re.search(r"(?<![a-z])" + re.escape(i) + r"(?![a-z])", propre)]
    if ajoutes:
        return f"ingrédient absent des étiquettes de ce compte : {ajoutes[0]}"
    if type_texte == "relances":
        questions = json.loads(texte) if texte.startswith("[") else []
        if len(questions) != 2 or not all(q.strip().endswith("?") for q in questions):
            return "il faut 2 questions de relance qui finissent par « ? »"
        if any(PASSE_PARTOUT.search(q) for q in questions):
            return "relance passe-partout"
        if mots_ancres is not None and not all({normaliser(m)[:5] for m in re.findall(r"[A-Za-zÀ-ÿ]{4,}", q) if normaliser(m) not in MOTS_VIDES} & mots_ancres
                                                for q in questions):
            return "relance sans lien avec ce client ou cet événement"
    if type_texte == "fait":
        manquants = [n for n in obligatoires if n not in NOMBRES.findall(texte)]
        if manquants:
            return f"le fait ne cite pas les nombres de la détection : {', '.join(manquants)}"
    return ""


def interroger(consigne, modele, graine=7):
    """Un appel au LLM local. Aucune donnée ne sort de la machine."""
    corps = json.dumps({"model": modele, "prompt": consigne, "stream": False, "format": "json",
                        "options": {"temperature": TEMPERATURE, "seed": graine, "num_predict": 400}}).encode()
    requete = urllib.request.Request(OLLAMA, data=corps, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(requete, timeout=180) as reponse:
            brut = json.loads(reponse.read())["response"]
    except urllib.error.URLError as erreur:
        raise SystemExit(f"ERREUR : Ollama ne répond pas sur {OLLAMA} ({erreur}).\n"
                         f"Ouvrir l'application Ollama, puis : ollama pull {modele}")
    try:
        return json.loads(brut)
    except json.JSONDecodeError:
        return {}


def reponse_en_textes(reponse):
    """La réponse du modèle -> un texte par type, en texte simple."""
    textes = {}
    for t in TYPES:
        valeur = reponse.get(t, "")
        if t == "relances":   # gardées en liste : l'app les affiche une par une
            questions = [re.sub(r"\s+", " ", str(v)).strip() for v in (valeur if isinstance(valeur, list) else [valeur])]
            questions = [q for q in questions if q]
            textes[t] = json.dumps(questions, ensure_ascii=False) if questions else ""
            continue
        if isinstance(valeur, list):
            valeur = " ".join(str(v).strip().rstrip(".") + "." for v in valeur if str(v).strip())
        textes[t] = re.sub(r"\s+", " ", str(valeur)).strip()
    return textes


def existant():
    if not SORTIE.exists():
        return pd.DataFrame(columns=COLONNES)
    return lire(SORTIE).reindex(columns=COLONNES, fill_value="")


def relire(rang_max=0):
    """Relecture dans le terminal : o = valide, n = rejete, Entrée = plus tard, q = quitter.
    Chaque réponse est enregistrée tout de suite : on peut s'arrêter et reprendre."""
    textes = existant()
    appels = lire(MART / "mrt_liste_appels.csv").set_index(["evenement_id", "compte_id"])
    a_voir = []
    for i, r in textes[textes["statut_validation"] == "a_relire"].iterrows():
        cle = (r["evenement_id"], r["compte_id"])
        if cle not in appels.index:
            continue
        a = appels.loc[cle]
        if rang_max and not (a["groupe_appel"] == "clients" and int(a["rang"]) <= rang_max):
            continue
        a_voir.append((r["evenement_id"], a["groupe_appel"], int(a["rang"]), TYPES.index(r["type_texte"]), i))
    if not a_voir:
        print("Rien à relire" + (f" parmi les clients de rang {rang_max} ou moins." if rang_max else "."))
        return 0
    initiales = input("Tes initiales : ").strip() or "?"
    precedent = None
    for numero, (_, _, _, _, i) in enumerate(sorted(a_voir), start=1):
        r = textes.loc[i]
        cle = (r["evenement_id"], r["compte_id"])
        if cle != precedent:
            a = appels.loc[cle]
            print("\n" + "═" * 78)
            print(f"{cle[0]} · {a['nom_compte']} ({a['statut']}, rang {a['rang']}) : "
                  f"{a['nb_probable']} probables sur {a['nb_produits_analyses']} analysés, {a['nb_possible']} possibles")
            precedent = cle
        texte = r["texte"]
        if r["type_texte"] == "relances":
            texte = "\n    ".join(json.loads(texte))
        print(f"\n{numero}/{len(a_voir)}  {r['type_texte']} :\n    {texte}")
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
    options = argparse.ArgumentParser(description="Textes du LLM local pour la liste d'appels")
    options.add_argument("--modele", default=MODELE_DEFAUT)
    options.add_argument("--limite", type=int, default=0, help="n'traiter que les N premières lignes d'appel")
    options.add_argument("--rejouer", action="store_true", help="refaire aussi les textes « a_relire »")
    options.add_argument("--refaire-rejetes", action="store_true",
                         help="refaire aussi les textes « rejete » (un texte « valide » n'est jamais réécrit)")
    options.add_argument("--arguments", action="store_true",
                         help="générer aussi les arguments (par défaut non : le modèle y invente des promesses)")
    options.add_argument("--refaire-anciens", action="store_true",
                         help="refaire les textes écrits avec une ancienne consigne, même ceux déjà relus")
    options.add_argument("--refaire", action="append", default=[], choices=PAR_DEFAUT,
                         help="refaire ce type de texte pour tous les appels, même relu (ex. --refaire relances)")
    options.add_argument("--relire", action="store_true", help="relire dans le terminal : o = valide, n = rejete, q = quitter")
    options.add_argument("--rang-max", type=int, default=0,
                         help="avec --relire : seulement les clients de ce rang ou mieux (2 = les textes de la démo d'abord)")
    args = options.parse_args(argv)
    if args.relire:
        return relire(args.rang_max)

    appels = lire(MART / "mrt_liste_appels.csv")
    impact = lire(GOLD / "gld_fct_impact_produit.csv")
    evenements = lire(GOLD / "gld_dim_evenements.csv").set_index("evenement_id")
    comptes = lire(GOLD / "gld_dim_comptes.csv").set_index("compte_id")
    marques = comptes["marques"].str.split("|")
    regles = lire(SILVER / "evenements/slv_ref_regles_detection.csv")
    tous_ingredients = sorted({normaliser(n) for n in regles["nom_usuel"]})
    if args.limite:
        appels = appels.head(args.limite)

    deja = existant()
    figes = ["valide"] if args.refaire_rejetes else FIGES
    # on fige chaque texte relu, pas tout le couple événement + compte :
    # une question validée ne doit pas empêcher d'écrire le fait qui manque
    figees = {(r.evenement_id, r.compte_id, r.type_texte) for r in deja.itertuples() if r.statut_validation in figes}
    a_relire = {(r.evenement_id, r.compte_id, r.type_texte) for r in deja.itertuples() if r.statut_validation == "a_relire"}
    # on ne retire que ce qu'on va refaire : les « a_relire » avec --rejouer, les « rejete » avec --refaire-rejetes
    a_retirer = (["a_relire"] if args.rejouer else []) + (["rejete"] if args.refaire_rejetes else [])
    garder = deja[~deja["statut_validation"].isin(a_retirer)]
    if args.refaire_anciens:
        # nouvelle consigne : les textes écrits avec une ancienne consigne sont refaits, même relus
        anciens = deja["version_consigne"] != VERSION_CONSIGNE
        refaits = {(r.evenement_id, r.compte_id, r.type_texte) for r in deja[anciens].itertuples()}
        figees -= refaits
        a_relire -= refaits   # sinon un ancien texte en attente est retiré du fichier sans être refait
        garder = garder[garder["version_consigne"] == VERSION_CONSIGNE]
    if args.refaire:   # ex. --refaire relances : nouvelle consigne pour un seul type de texte
        figees = {c for c in figees if c[2] not in args.refaire}
        a_relire = {c for c in a_relire if c[2] not in args.refaire}
        garder = garder[~garder["type_texte"].isin(args.refaire)]
    types = TYPES if args.arguments else PAR_DEFAUT

    faits_decides = {(r.evenement_id, r.compte_id): r.texte for r in deja.itertuples()
                     if r.type_texte == "fait" and r.statut_validation == "valide"}

    lignes, rejets = [], []
    for appel in appels.to_dict("records"):
        cle = (appel["evenement_id"], appel["compte_id"])
        types_compte = types if appel["statut"] == "client" else [t for t in types if t in PROSPECTS]
        nombres = re.findall(r"\d+", faits_decides.get(cle, ""))
        perime = cle in faits_decides and (str(appel["nb_probable"]) not in nombres
                                   or str(appel["nb_produits_analyses"]) not in nombres)
        if perime:
            print(f"  {cle[0]} {cle[1]} : texte périmé, régénéré (les chiffres ont changé)")
            garder = garder[~((garder["evenement_id"] == cle[0]) & (garder["compte_id"] == cle[1]))]
            a_faire = types_compte
        else:
            a_faire = [t for t in types_compte if cle + (t,) not in figees and (args.rejouer or cle + (t,) not in a_relire)]
            if not a_faire:
                continue
        produits = impact[(impact["evenement_id"] == cle[0]) & impact["marque"].isin(marques.get(cle[1], []))
                          & (impact["niveau"] == "probable")]
        compte = comptes.loc[cle[1]].to_dict() if cle[1] in comptes.index else None
        bloc = faits(appel, produits, evenements.loc[cle[0]], compte)
        autorises = nombres_autorises(bloc)
        hors_faits = vocabulaire_hors_faits(bloc, tous_ingredients)
        obligatoires = [str(appel["nb_probable"]), str(appel["nb_produits_analyses"])]
        mots_ancres = ancres(bloc)
        textes, motifs = {}, {}
        for graine in (7, 8, 9):   # un texte refusé a droit à deux autres essais, avec une autre graine
            reponse = reponse_en_textes(interroger(CONSIGNE.format(faits=bloc), args.modele, graine))
            for type_texte in a_faire:
                if type_texte in textes:
                    continue
                motif = controler(reponse[type_texte], autorises, type_texte, obligatoires, hors_faits, mots_ancres)
                if motif:
                    motifs[type_texte] = motif
                else:
                    textes[type_texte] = reponse[type_texte]
            if len(textes) == len(a_faire):
                break
        for type_texte in a_faire:
            motif = "" if type_texte in textes else motifs[type_texte]
            if motif:
                rejets.append(f"{cle[0]} {cle[1]} {type_texte} : {motif}")
                continue
            lignes.append({"evenement_id": cle[0], "compte_id": cle[1], "type_texte": type_texte,
                           "texte": textes[type_texte], "origine": "llm", "modele": args.modele,
                           "date_generation": AUJOURDHUI, "statut_validation": "a_relire", "relu_par": "",
                           "version_consigne": VERSION_CONSIGNE})
        print(f"{cle[0]} {cle[1]} {appel['nom_compte']} : {len([l for l in lignes if (l['evenement_id'], l['compte_id']) == cle])}/{len(a_faire)} textes gardés")

    sortie = pd.concat([garder, pd.DataFrame(lignes, columns=COLONNES)], ignore_index=True)
    sortie = sortie.drop_duplicates(subset=["evenement_id", "compte_id", "type_texte"], keep="last")
    ecrire(sortie[COLONNES], SORTIE)

    print(f"\n{len(lignes)} textes générés, {len(rejets)} refusés par les contrôles, "
          f"{len(sortie[sortie['statut_validation'] == 'valide'])} déjà validés par une personne")
    for r in rejets:
        print("  refusé :", r)
    print(f"\nÀ relire : ouvrir {SORTIE.relative_to(SORTIE.parents[2])}, "
          f"mettre « valide » ou « rejete » dans statut_validation et ses initiales dans relu_par.")
    print("L'API n'affiche que les textes « valide » ; pour les autres elle garde le gabarit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
