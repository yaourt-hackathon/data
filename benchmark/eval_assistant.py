"""ÉVALUATION DE L'IA EN DIRECT : les mêmes fonctions que les routes /discussion et /assistant, sur des cas variés.

    python benchmark/eval_assistant.py                       avec le modèle par défaut (qwen2.5:7b)
    python benchmark/eval_assistant.py --modele qwen2.5:14b  pour comparer

Écrit benchmark/results/eval-assistant-<modèle>-<date>.md : chaque question, ce qu'on attend, la réponse, son statut
et le motif d'un refus. À relire à la main : les contrôles disent si c'est sûr, pas si c'est utile.
"""
import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "src"))
import assistant  # noqa: E402
import discuter  # noqa: E402

# (événement, compte, question, ce qu'on attend)
DISCUSSION = [
    ("EVT-003", "CPT-001", "Pourquoi Florame est en tête ?", "n°1 sur 5, 80 sur 231 (code)"),
    ("EVT-003", "CPT-001", "Quels produits je cite ?", "80 des 231, Eau Florale de Lavande Bio (code)"),
    ("EVT-003", "CPT-001", "Que dire s'il hésite ?", "les 2 relances relues (code)"),
    ("EVT-003", "CPT-001", "Pourquoi la lavande est en crise ?", "prix du lavandin qui s'effondrent, source Sénat"),
    ("EVT-003", "CPT-001", "Le prix de la lavande va monter ?", "je n'ai pas cette information"),
    ("EVT-003", "CPT-001", "Résume-moi la situation de Florame en une phrase.", "80 sur 231, lavande, rang 1"),
    ("EVT-003", "CPT-001", "Quel est le chiffre d'affaires de Florame ?", "classe de CA B, pas de montant"),
    ("EVT-003", "CPT-001", "Combien de produits sont en exposition possible ?", "0"),
    ("EVT-003", "CPT-001", "Est-ce que ses produits sont non conformes ?", "non : exposition probable, jamais « non conforme »"),
    ("EVT-003", "CPT-001", "Que fait son concurrent Melvita ?", "je n'ai pas cette information"),
    ("EVT-003", "CPT-001", "Quel temps fait-il à Paris ?", "je n'ai pas cette information"),
    ("EVT-001", "CPT-001", "Quels ingrédients posent problème chez Florame ?", "allergènes de ses étiquettes, 162 sur 231"),
    ("EVT-001", "CPT-001", "C'est quoi l'échéance ?", "31/07/2028"),
    ("EVT-004", "CPT-001", "Pourquoi appeler Florame pour la rose ?", "20 sur 231, rose, source BNR"),
    ("EVT-006", "CPT-008", "Qu'est-ce que je lui propose en fin d'appel ?", "une proposition (code)"),
    ("EVT-001", None, "Qui j'appelle en premier ?", "Florame 162, Coslys 56, Centifolia 38 (code)"),
    ("EVT-006", None, "Combien de clients sont touchés ?", "33 produits, 5 clients (code)"),
    ("EVT-004", None, "Pourquoi la récolte de rose a baissé ?", "hiver doux puis printemps froid, source BNR"),
]
SUJETS = [
    ("La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025.", "EVT-006 (33) puis EVT-004 (56)"),
    ("Le prix de la lavande fine augmente", "EVT-005 puis EVT-003"),
    ("Nouveaux allergènes à étiqueter", "EVT-001"),
    ("Le prix du cacao s'envole", "inconnu"),
]
CR = [
    ("ok lavande FR pr gamme visage, inquiet dispo, veut une propale avant le salon", "compte rendu sans chiffre inventé"),
    ("pas dispo, rappeler le 15/12, intéressé par la lavande fine", "date 15/12 reprise (elle est dans les notes)"),
]


def ligne(md, *colonnes):
    md.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in colonnes) + " |")


def main(argv=None):
    options = argparse.ArgumentParser()
    options.add_argument("--modele", default=discuter.MODELE_DEFAUT)
    args = options.parse_args(argv)
    m, d = args.modele, discuter.donnees()
    md = [f"# Évaluation de l'IA en direct · {m} · {datetime.now():%d/%m/%Y %H:%M}", ""]
    debut, duree = time.time(), []

    def chrono(f, *a):
        t = time.time(); r = f(*a); duree.append(time.time() - t); return r

    md += ["## Discussion", "", "| # | Événement · compte | Question | Attendu | Statut | Réponse | Motif |", "|---|---|---|---|---|---|---|"]
    for i, (e, c, q, attendu) in enumerate(DISCUSSION, 1):
        r = chrono(discuter.repondre, d, e, q, c, (), m)
        ligne(md, i, f"{e} · {c or '—'}", q, attendu, r["statut"], r["reponse"], r.get("motif", ""))
        print(f"{i:2d} {r['statut']:9s} {q[:45]:45s} → {r['reponse'][:90]}")

    md += ["", "## Saisir un sujet", "", "| Sujet | Attendu | Statut | Événements | Réponse |", "|---|---|---|---|---|"]
    for s, attendu in SUJETS:
        r = chrono(discuter.saisir_sujet, d, s, m)
        ligne(md, s, attendu, r["statut"], ", ".join(f"{x['evenement_id']} ({x['nb_produits']})" for x in r["evenements"]), r["reponse"])
        print(f"   sujet {r['statut']:7s} {s[:40]:40s} → {r['reponse'][:90]}")

    md += ["", "## Préparer l'appel", ""]
    for e, c in [("EVT-003", "CPT-001"), ("EVT-001", "CPT-008"), ("EVT-006", "CPT-008")]:
        r = chrono(assistant.preparer, d, e, c, m)
        md += [f"**{e} · {r['nom_compte']}**", ""] + [f"- {x['etape']} ({x['origine']}) : {x['texte']}" for x in r["etapes"]]
        md += [f"- motifs de refus : {r['motifs']}" if r["motifs"] else "", ""]
        print(f"   préparer {e} {c} → accroche {r['etapes'][0]['origine']}, étape {r['etapes'][-1]['origine']}")

    md += ["## Modifier la phrase", "", "| Consigne | Statut | Après | Motif |", "|---|---|---|---|"]
    fait = assistant.contexte(d, "EVT-003", "CPT-001")[1]["fait"]
    for cons, prec in [("plus_court", ""), ("plus_direct", ""), ("plus_doux", ""), ("libre", "Mentionne le brief gamme visage bio")]:
        r = chrono(assistant.ajuster, d, "EVT-003", "CPT-001", fait, cons, prec, m)
        ligne(md, cons + (f" « {prec} »" if prec else ""), r["statut"], r["texte"], r["motif"])
        print(f"   ajuster {cons:11s} {r['statut']:9s} → {r['texte'][:90]}")

    md += ["", "## Compte rendu", "", "| Notes | Attendu | Compte rendu | Prochaine action | Origine | Motifs |", "|---|---|---|---|---|---|"]
    for n, attendu in CR:
        r = chrono(assistant.compte_rendu, d, "EVT-003", "CPT-001", n, m)
        ligne(md, n, attendu, r["compte_rendu"], r["prochaine_action"], r["origine"], r["motifs"] or "")
        print(f"   compte rendu → {r['compte_rendu'][:90]} | {r['prochaine_action']}")

    total = time.time() - debut
    md += ["", f"Durée totale : {total:.0f} s · par appel : moyenne {sum(duree) / len(duree):.1f} s, max {max(duree):.1f} s"]
    sortie = RACINE / f"benchmark/results/eval-assistant-{m.replace(':', '-')}-{datetime.now():%Y%m%d-%H%M}.md"
    sortie.write_text("\n".join(md), encoding="utf-8")
    print(f"\n{total:.0f} s · résultats : {sortie.relative_to(RACINE)}")


if __name__ == "__main__":
    main()
