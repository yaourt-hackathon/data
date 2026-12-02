"""ASSISTANT D'APPEL : la fiche client devient l'endroit où le commercial prépare son appel avec l'IA.

    python src/assistant.py preparer EVT-003 CPT-001                       le déroulé de l'appel
    python src/assistant.py ajuster  EVT-003 CPT-001 --consigne plus_court ré-écrire le fait (ou --texte "…")
    python src/assistant.py compte-rendu EVT-003 CPT-001 --notes "…"       après l'appel : notes -> compte rendu

La discussion libre est dans discuter.py. Ici, trois gestes précis, mêmes règles :
le code donne les faits (gold + mart), l'IA ne fait que rédiger, les contrôles filtrent.
Ce qui a déjà été relu (fait, question, relances) est repris tel quel : l'IA n'écrit que ce qui manque.
Une phrase refusée par les contrôles est remplacée par celle du code, jamais par un texte inventé.
"""
import argparse
import json
import re
import sys

from commun import normaliser
from discuter import (TEMPS_RELATIF, ModeleIndisponible, appeler, controler, donnees, faits_compte,
                      ingredients_connus, journaliser)
from textes_ia import MODELE_DEFAUT, NOMBRES, date_fr, vocabulaire_hors_faits

REGLES = """Règles :
- C'est un appel au téléphone : ton oral, phrases courtes, comme on parle. Jamais de formule de lettre (« Madame, Monsieur »).
- N'emploie que les faits et les chiffres ci-dessous. N'ajoute aucune connaissance générale (prix, pénurie, autre marque).
- Ne parle jamais de non-conformité, d'interdiction ou de sanction. Dis « exposition probable ».
- Ne promets rien au nom de Givaudan, n'invente ni date ni délai.
- Vouvoiement, en français."""

CONSIGNE_PREPARER = """Tu aides un Key Account Manager (KAM) à préparer l'appel d'un client.
Le fait, la question et les relances sont déjà écrits et relus (ci-dessous). Écris seulement :
- « accroche » : la première phrase de l'appel, courte (moins de 25 mots) et naturelle, qui rappelle le dernier échange
  noté dans la relation. On parle à une personne, pas à la marque (« Bonjour, … », pas « Bonjour Florame »). Pas de dramatisation ;
- « prochaine_etape » : une proposition d'action à faire ensemble en fin d'appel (un point avec son équipe,
  un échange sur ses prochains lancements…), sous forme de question, différente de la question et des relances.
{regles}

L'accroche cite {rappel}. Exemple de ton : « Bonjour, je vous appelle suite à notre échange du 03/09 sur votre gamme solaire. »
La prochaine étape propose quelque chose de concret à faire ensemble, pas une question sur ce que pense le client.
Exemples : « On organise un point avec votre équipe technique pour regarder ces produits ? »
« Je vous envoie la liste des produits concernés et on en reparle avec votre équipe ? »

Réponds en JSON : {{"accroche": "...", "prochaine_etape": "..."}}

Déjà écrits : {deja}

Faits :
{faits}"""

CONSIGNE_AJUSTER = """Tu aides un Key Account Manager (KAM) à ajuster une phrase qu'il va dire à son client.
Consigne : {consigne}
- Une ou deux phrases. Garde tous les chiffres du texte d'origine.
- N'ajoute ni produit, ni fait, ni conseil qui ne sont pas dans le texte d'origine ou dans la consigne.
{regles}

Exemples (produit fictif, ne pas recopier) :
- plus court : « Votre Gel Douche Fraîcheur contient du limonène, un ingrédient visé. 12 de vos 40 produits analysés sont en
  exposition probable. » → « 12 de vos 40 produits sont en exposition probable, dont votre Gel Douche Fraîcheur. »
- plus direct : même texte → « Votre Gel Douche Fraîcheur contient du limonène : 12 de vos 40 produits sont en exposition probable. »
- consigne libre « parle de notre rendez-vous de septembre » : même texte → « Depuis notre rendez-vous de septembre, on a regardé vos
  étiquettes : 12 de vos 40 produits sont en exposition probable, dont votre Gel Douche Fraîcheur. »
Pas de conseil au client, pas de question en plus.

Réponds en JSON : {{"texte": "..."}}

Faits :
{faits}

Texte d'origine : {texte}
Consigne à appliquer : {consigne}{a_citer}"""

CONSIGNE_INTRO = """Un Key Account Manager (KAM) va lire ce texte à son client au téléphone :
« {texte} »
Écris seulement une courte introduction (moins de 20 mots) à dire juste avant, qui cite : « {cite} ».
Pas de conseil, ton oral. Pour situer l'échange dans le temps, donne sa date ({date}), jamais « récemment ».
Elle se termine par une virgule ou deux-points.

Réponds en JSON : {{"intro": "..."}}

Faits :
{faits}"""

CONSIGNES = {"plus_court": "Raccourcis-le en une seule phrase.",
             "plus_direct": "Rends-le plus direct : va droit au fait, sans formule de politesse.",
             "plus_doux": "Rends-le plus doux et plus ouvert, sans minimiser les chiffres.",
             "libre": ""}

CONSIGNE_COMPTE_RENDU = """Un Key Account Manager (KAM) vient d'appeler son client. Il a pris des notes en vrac.
Écris :
- « compte_rendu » : 2 phrases propres, à la troisième personne, qui disent seulement ce que les notes disent.
  Pas de chiffre de la détection, pas d'interprétation ;
- « prochaine_action » : une seule action concrète pour le KAM, qui commence par un verbe à l'infinitif.
Si les notes ne donnent pas de date, n'en invente pas.
{regles}

Exemple. Notes : « ok pr échantillons, rappeler mardi, hésite sur le prix »
{{"compte_rendu": "Le client accepte de recevoir des échantillons. Il hésite encore sur le prix et souhaite être rappelé mardi.",
  "prochaine_action": "Envoyer les échantillons et rappeler le client mardi."}}

Réponds en JSON : {{"compte_rendu": "...", "prochaine_action": "..."}}

Client : {client}

Notes du KAM : {notes}"""


# un appel n'est pas un courrier
FORMULES = re.compile(r"madame|monsieur|je me permets|je vous prie|cordialement|veuillez|n'h[ée]sitez pas", re.I)
ACTION = re.compile(r"\b(on|ensemble|point|rendez|echantillon|envoi|equipe|visio|reunion|rencontr|organis|planifi|caler"
                    r"|fix|rappel|proposition|devis|essai|test|semaine|demo)")
COURT = 160   # accroche et prochaine étape : une phrase dite au téléphone, environ 25 mots
ELISION = re.compile(r"\b[ld]'[bcdfgjkmnpqrstvwxz]", re.I)   # « l'client » : le modèle a raté une phrase


def mots(texte):
    """Les mots porteurs (5 lettres et plus), ramenés à leur début : pour voir ce que l'IA a ajouté."""
    return {normaliser(m)[:6] for m in re.findall(r"[A-Za-zÀ-ÿ]{5,}", texte)}


def recopie_format(texte, d):
    """« Composition Relax (lavande) » : le format interne des faits recopié tel quel."""
    connus = set(ingredients_connus(d["impact"]))
    return any(normaliser(x).strip() in connus for x in re.findall(r"\(([^)]{3,40})\)", texte))


def contexte(d, evenement_id, compte_id):
    """Les faits, les textes relus du client et le vocabulaire interdit (ingrédients absents de ses étiquettes)."""
    bloc = faits_compte(d, evenement_id, compte_id)   # KeyError si le compte n'est pas dans la liste d'appels
    t = d["textes"]
    t = t[(t["evenement_id"] == evenement_id) & (t["compte_id"] == compte_id) & (t["statut_validation"] == "valide")]
    relus = dict(zip(t["type_texte"], t["texte"]))
    appel = d["appels"][(d["appels"]["evenement_id"] == evenement_id) & (d["appels"]["compte_id"] == compte_id)].iloc[0]
    nombres = NOMBRES.findall(relus.get("fait", ""))
    if relus.get("fait") and not (appel["nb_probable"] in nombres and appel["nb_produits_analyses"] in nombres):
        relus.pop("fait")   # périmé : les chiffres ont changé depuis la relecture, on reprend le gabarit du code
    return bloc, relus, appel, vocabulaire_hors_faits(bloc, ingredients_connus(d["impact"]))


def rediger(consigne, bloc, hors_faits, champs, modele, min_mots=None, verifier=None, d=None):
    """Deux essais. Rend {champ: texte} pour les champs gardés, et le dernier motif de refus de chaque champ.
    verifier : {champ: fonction(texte) -> motif}, les contrôles propres à chaque geste."""
    gardes, motifs = {}, {}
    for graine in (7, 8, 9):   # trois essais, puis le filet de sécurité du code
        r = appeler(consigne, modele, graine)
        for champ in champs:
            if champ in gardes:
                continue
            texte = re.sub(r"\s+", " ", str(r.get(champ, ""))).strip()
            motif = controler(texte, bloc, hors_faits, **({"min_mots": min_mots[champ]} if min_mots else {}))
            if not motif and FORMULES.search(texte):
                motif = "formule de lettre : c'est un appel"
            if not motif and ELISION.search(texte):
                motif = "phrase mal écrite (élision)"
            if not motif and d is not None and recopie_format(texte, d):
                motif = "recopie le format interne des faits"
            if not motif and verifier and champ in verifier:
                motif = verifier[champ](texte)
            if motif:
                motifs[champ] = motif
            else:
                gardes[champ] = texte
        if len(gardes) == len(champs):
            break
    return gardes, {c: m for c, m in motifs.items() if c not in gardes}


def etape(nom, texte, origine):
    return {"etape": nom, "texte": texte, "origine": origine}


def preparer(d, evenement_id, compte_id, modele=MODELE_DEFAUT):
    """Le déroulé de l'appel : accroche (IA), fait et question (relus), relances (relues), prochaine étape (IA)."""
    bloc, relus, appel, hors_faits = contexte(d, evenement_id, compte_id)
    compte = d["comptes"].loc[compte_id]
    deja = [relus.get("question", appel["question"])] + (json.loads(relus["relances"]) if relus.get("relances") else [])

    def accroche_ok(t):
        if len(t) > COURT or len(re.findall(r"[.!?](\s|$)", t)) > 1:
            return "accroche trop longue (une phrase courte)"
        if re.match(r"(bonjour|salut)\W+" + re.escape(appel["nom_compte"].lower()), t.lower()):
            return "parle à la marque comme à une personne"
        if TEMPS_RELATIF.search(t):
            return "temps relatif inventé (« il y a quelques jours ») : reprendre la date"
        objet, date = compte["objet_dernier_contact"], date_fr(compte["dernier_contact"]) if compte["dernier_contact"] else ""
        if (objet or date) and not ((date and date in t) or (objet and len(mots(objet) & mots(t)) >= max(1, len(mots(objet)) // 2))):
            return "ne reprend ni la date ni l'objet du dernier échange"
        return ""

    def etape_ok(t):
        if not t.endswith("?"):
            return "la prochaine étape doit être une question"
        if len(t) > COURT:
            return "prochaine étape trop longue"
        proches = [q for q in deja if len(mots(t) & mots(q)) >= 0.6 * max(1, len(mots(t)))]
        if proches:
            return "répète la question ou une relance"
        # « Pourriez-vous me faire part de vos préoccupations ? » relance la discussion mais ne propose rien
        if not ACTION.search(normaliser(t)):
            return "ne propose pas d'action à faire ensemble"
        return ""

    a_citer = " et ".join(x for x in (f"la date {date_fr(compte['dernier_contact'])}" if compte["dernier_contact"] else "",
                                     f"l'objet « {compte['objet_dernier_contact']} »" if compte["objet_dernier_contact"] else "") if x)
    gardes, motifs = rediger(CONSIGNE_PREPARER.format(regles=REGLES, faits=bloc, deja=" | ".join(deja),
                                                      rappel=a_citer or "le dernier échange"), bloc, hors_faits,
                             ["accroche", "prochaine_etape"], modele,
                             verifier={"accroche": accroche_ok, "prochaine_etape": etape_ok}, d=d)
    rappel = (f" après notre échange du {date_fr(compte['dernier_contact'])}"
              + (f" sur le {compte['objet_dernier_contact']}" if compte["objet_dernier_contact"] else "")
              if compte["dernier_contact"] else "")
    origine = lambda champ: "ia_non_relue" if champ in gardes else "code"
    relances = json.loads(relus["relances"]) if relus.get("relances") else []
    etapes = [etape("Accroche", gardes.get("accroche", f"Bonjour, je vous appelle{rappel}."), origine("accroche")),
              etape("Le fait", relus.get("fait", appel["fait"]), "relu" if "fait" in relus else "code"),
              etape("La question", relus.get("question", appel["question"]), "relu" if "question" in relus else "code")]
    etapes += [etape(f"Si le client hésite ({i})", q, "relu") for i, q in enumerate(relances, 1)]
    etapes.append(etape("Prochaine étape", gardes.get("prochaine_etape",
                        "Voulez-vous qu'on regarde ensemble ces produits avec votre équipe technique ?"), origine("prochaine_etape")))
    evenement = d["evenements"].loc[evenement_id]
    r = {"evenement_id": evenement_id, "compte_id": compte_id, "nom_compte": appel["nom_compte"], "etapes": etapes,
         "source_nom": evenement["source_nom"], "source_url": evenement["source_url"], "modele": modele,
         "motifs": motifs}
    journaliser({"evenement_id": evenement_id, "compte_id": compte_id, "question": "[préparer l'appel]",
                 "reponse": " | ".join(e["texte"] for e in etapes if e["origine"] == "ia_non_relue"),
                 "statut": "preparer", "motif": "; ".join(f"{c} : {m}" for c, m in motifs.items()), "modele": modele})
    return r


def ajuster(d, evenement_id, compte_id, texte, consigne="plus_court", precision="", modele=MODELE_DEFAUT):
    """Ré-écrit une phrase selon la consigne du commercial, en gardant ses chiffres. Refusée : on rend la phrase d'origine."""
    bloc, _, _, hors_faits = contexte(d, evenement_id, compte_id)
    demande = precision.strip() if consigne == "libre" else CONSIGNES[consigne]
    if not demande:
        raise ValueError("consigne « libre » sans précision")
    # la source reste telle quelle, à la fin : le modèle ne ré-écrit que la phrase
    coeur, _, source = texte.partition(" Source :")
    source = f" Source :{source}" if source else ""
    bloc_texte = bloc + f"\n- Texte d'origine : {coeur}"   # ses chiffres à lui sont autorisés aussi
    longueur_max = {"plus_court": 0.9, "plus_direct": 1.0, "plus_doux": 1.4, "libre": 1.6}[consigne] * len(coeur) + 10
    # en plus de la phrase et de la consigne : le nom du client, sa relation et le sujet, qu'il peut demander de citer
    fiche = " ".join(l for l in bloc.splitlines() if l.startswith(("- Compte", "- Relation", "- Événement")))
    permis = mots(coeur) | mots(precision) | mots(fiche)
    ajouts_max = {"plus_court": 2, "plus_direct": 3, "plus_doux": 6, "libre": 8}[consigne]

    def texte_ok(t):
        if len(t) > longueur_max:
            return "plus long que permis pour cette consigne"
        ajoutes = mots(t) - permis
        if len(ajoutes) > ajouts_max:
            return f"ajoute trop de mots ({', '.join(sorted(ajoutes)[:4])}…)"
        demandes = mots(precision) - mots(coeur) - {normaliser(m)[:6] for m in ("mentionne", "ajoute", "parle", "rappelle", "précise", "dis")}
        if consigne == "libre" and demandes and len(demandes & mots(t)) < len(demandes) / 2:
            return "n'applique pas la consigne"
        return ""

    # « Mentionne le brief gamme visage bio » -> la phrase doit citer « brief gamme visage bio »
    cite = re.sub(r"^(mentionne|ajoute|parle de|rappelle|précise|dis|cite)\s+(le |la |les |l'|du |de la |des |notre |nos )?", "",
                  precision.strip(), flags=re.I) if consigne == "libre" else ""
    a_citer = f"\nLa nouvelle phrase doit citer : « {cite} »." if cite else ""
    gardes, motifs = rediger(CONSIGNE_AJUSTER.format(consigne=demande, regles=REGLES, texte=coeur, faits=bloc, a_citer=a_citer),
                             bloc_texte, hors_faits, ["texte"], modele, min_mots={"texte": 4},
                             verifier={"texte": texte_ok}, d=d)
    nouveau = gardes.get("texte", "")
    perdus = [n for n in NOMBRES.findall(coeur) if n not in NOMBRES.findall(nouveau)]
    if nouveau and perdus:
        motifs["texte"], nouveau = f"chiffre perdu : {', '.join(perdus)}", ""
    if not nouveau and cite:
        # le petit modèle perd les chiffres en ré-écrivant : il écrit seulement une introduction, la phrase reste intacte
        cite_ok = lambda t: "" if len(mots(cite) & mots(t)) >= len(mots(cite)) / 2 else "n'applique pas la consigne"
        compte = d["comptes"].loc[compte_id]
        date = date_fr(compte["dernier_contact"]) if compte["dernier_contact"] else "inconnue"
        intro, motifs_intro = rediger(CONSIGNE_INTRO.format(texte=coeur, cite=cite, faits=bloc, date=date), bloc, hors_faits, ["intro"], modele,
                                      min_mots={"intro": 3}, verifier={"intro": lambda t: cite_ok(t) or ("" if len(t) <= 140 else "trop longue")},
                                      d=d)
        if intro:
            debut = intro["intro"].rstrip(" ,:;.") + ", "
            nouveau = debut + coeur[0].lower() + coeur[1:] if not coeur[:2].isupper() else debut + coeur
            motifs.pop("texte", None)
        else:
            motifs["texte"] = motifs.get("texte", "") + " ; intro : " + motifs_intro.get("intro", "")
    nouveau = (nouveau.rstrip() + source) if nouveau else ""
    r = {"evenement_id": evenement_id, "compte_id": compte_id, "consigne": consigne, "texte_origine": texte,
         "texte": nouveau or texte, "statut": "non_relue" if nouveau else "refusee", "motif": motifs.get("texte", ""),
         "modele": modele}
    journaliser({"evenement_id": evenement_id, "compte_id": compte_id, "question": f"[ajuster : {demande}] {texte}",
                 "reponse": r["texte"], "statut": "ajuster_" + r["statut"], "motif": r["motif"], "modele": modele})
    return r


def compte_rendu(d, evenement_id, compte_id, notes, modele=MODELE_DEFAUT):
    """Après l'appel : les notes en vrac -> un compte rendu propre et la prochaine action. Rien n'est écrit dans le CRM."""
    bloc, _, appel, hors_faits = contexte(d, evenement_id, compte_id)
    client = " ".join(l for l in bloc.splitlines() if l.startswith(("- Compte", "- Relation", "- Événement")))
    bloc_notes = f"- Notes du KAM : {notes}"   # seuls chiffres permis : ceux des notes, pas ceux de la détection
    hors_faits = [i for i in hors_faits if i not in normaliser(notes)]   # « lavande fine » écrit par le KAM n'est pas inventé
    gardes, motifs = rediger(CONSIGNE_COMPTE_RENDU.format(regles=REGLES, client=client, notes=notes.strip()),
                             bloc_notes, hors_faits, ["compte_rendu", "prochaine_action"], modele,
                             min_mots={"compte_rendu": 6, "prochaine_action": 3}, d=d)
    r = {"evenement_id": evenement_id, "compte_id": compte_id, "notes": notes.strip(),
         "compte_rendu": gardes.get("compte_rendu", f"Notes du KAM : {notes.strip()}"),
         "prochaine_action": gardes.get("prochaine_action", ""),
         "origine": {c: ("ia_non_relue" if c in gardes else "code") for c in ("compte_rendu", "prochaine_action")},
         "ecrit_dans_crm": False, "modele": modele, "motifs": motifs}
    journaliser({"evenement_id": evenement_id, "compte_id": compte_id, "question": f"[compte rendu] {notes.strip()}",
                 "reponse": f"{r['compte_rendu']} | {r['prochaine_action']}", "statut": "compte_rendu",
                 "motif": "; ".join(f"{c} : {m}" for c, m in motifs.items()), "modele": modele})
    return r


def main(argv=None):
    options = argparse.ArgumentParser(description="Assistant d'appel : préparer, ajuster, compte rendu")
    options.add_argument("action", choices=["preparer", "ajuster", "compte-rendu"])
    options.add_argument("evenement"), options.add_argument("compte")
    options.add_argument("--consigne", default="plus_court", choices=list(CONSIGNES))
    options.add_argument("--precision", default="", help="avec --consigne libre : ce que vous voulez changer")
    options.add_argument("--texte", default=None, help="la phrase à ajuster (par défaut : le fait de la fiche)")
    options.add_argument("--notes", default="", help="vos notes après l'appel")
    options.add_argument("--modele", default=MODELE_DEFAUT)
    args = options.parse_args(argv)
    d, e, c = donnees(), args.evenement.upper(), args.compte.upper()
    try:
        if args.action == "preparer":
            r = preparer(d, e, c, args.modele)
            print(f"Préparer l'appel : {r['nom_compte']}\n")
            for x in r["etapes"]:
                marque = {"relu": "relu", "ia_non_relue": "IA, non relue", "code": "écrit par le code"}[x["origine"]]
                print(f"  {x['etape']} ({marque})\n    {x['texte']}\n")
            print(f"  Source : {r['source_nom']}")
        elif args.action == "ajuster":
            texte = args.texte or contexte(d, e, c)[1].get("fait") or contexte(d, e, c)[2]["fait"]
            r = ajuster(d, e, c, texte, args.consigne, args.precision, args.modele)
            print(f"Avant  : {r['texte_origine']}\nAprès  : {r['texte']}\n"
                  f"({'IA, non relue' if r['statut'] == 'non_relue' else 'refusée par les contrôles : ' + r['motif'] + ' ; on garde la phrase d’origine'})")
        else:
            if not args.notes:
                raise SystemExit("ERREUR : donner --notes \"…\"")
            r = compte_rendu(d, e, c, args.notes, args.modele)
            print(f"Compte rendu ({r['origine']['compte_rendu']}) :\n  {r['compte_rendu']}\n"
                  f"Prochaine action ({r['origine']['prochaine_action']}) :\n  {r['prochaine_action'] or '(à définir)'}\n"
                  f"(rien n'est écrit dans le CRM)")
    except KeyError as erreur:
        raise SystemExit(f"ERREUR : {erreur}")
    except ModeleIndisponible as erreur:
        raise SystemExit(f"ERREUR : {erreur}.\nOuvrir l'application Ollama, puis : ollama pull {args.modele}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
